from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APITestCase

from account_auth.models import CustomUser, InstanceSettings
from inventory.models import (
    ArticleAttachment, ArticleCategory, ArticleFieldValue, Barcode, CategoryField,
    Inventory, InventoryEntry, Label,
)
from modules.loans.models import Loan


class ReportsTests(APITestCase):
    url = "/api/reports/"

    def setUp(self):
        self.settings_row = InstanceSettings.get_solo()
        self.settings_row.enabled_modules = ["reports", "loans"]
        self.settings_row.save()
        self.user = CustomUser.objects.create_user(username="member")
        self.client.force_authenticate(self.user)
        self.inventory = Inventory.objects.create(name="Workshop")
        self.inventory.users.add(self.user)
        self.other = Inventory.objects.create(name="Kitchen")
        self.category = ArticleCategory.objects.create(inventory=self.inventory, name="Equipment")

    def entry(self, name, kind="article", **kwargs):
        return self.inventory.entries.create(name=name, type=kind, **kwargs)

    def report(self, **params):
        response = self.client.get(self.url, {"inventory": self.inventory.pk, **params})
        self.assertEqual(response.status_code, 200, response.content)
        groups = {}
        for group in response.json():
            groups.setdefault(group["reason"], []).extend(group["entries"])
        return groups

    def test_requires_enabled_module_membership_and_valid_parameters(self):
        params = {"inventory": self.inventory.pk}
        self.assertEqual(self.client.post(self.url, params).status_code, 405)
        self.assertEqual(self.client.get(self.url, {"inventory": self.other.pk}).status_code, 404)
        for query in ({}, dict(params, report="unknown"), dict(params, report="unused", months=6)):
            self.assertEqual(self.client.get(self.url, query).status_code, 400)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url, params).status_code, 401)
        self.client.force_authenticate(self.user)
        self.settings_row.enabled_modules = []
        self.settings_row.save()
        self.assertEqual(self.client.get(self.url, params).status_code, 404)

    def test_default_report_counts_gallery_photos_and_never_creates_labels(self):
        room = self.entry("Room", "area")
        box = self.entry("Kit", "box", parent=room)
        loose = self.entry("Drill")
        saw = self.entry("Saw", parent=box, category=self.category)
        InventoryEntry.objects.filter(pk=saw.pk).update(image="saw.jpg")
        camera = self.entry("Camera", parent=box, category=self.category)
        ArticleAttachment.objects.bulk_create([ArticleAttachment(entry=camera, file="cam.PNG", original_name="cam.PNG")])
        ArticleAttachment.objects.create(entry=loose, file="manual.pdf", original_name="manual.pdf")
        Label.objects.create(entry=saw, code="ABCDEFGH")
        self.other.entries.create(name="Spoon", type="article")

        groups = self.report()
        self.assertCountEqual([row["name"] for row in groups["photo"]], ["Kit", "Drill"])
        for reason in ("category", "location"):
            self.assertEqual([row["uuid"] for row in groups[reason]], [str(loose.pk)])
        self.assertCountEqual([row["name"] for row in groups["label"]], ["Room", "Kit", "Drill", "Camera"])
        self.assertEqual(Label.objects.count(), 1)

    def test_duplicate_barcodes_are_inventory_local_and_names_are_category_local(self):
        drill = self.entry("Power drill", category=self.category)
        typo = self.entry("POWER-Drilll", category=self.category)
        tools = ArticleCategory.objects.create(inventory=self.inventory, name="Tools")
        self.entry("Power drill", category=tools)
        self.entry("Power drill")
        self.entry("Power drill")
        saw = self.entry("Saw")
        self.other.users.add(self.user)
        foreign = self.other.entries.create(name="Mixer", type="article")
        for entry in (drill, saw, foreign):
            Barcode.objects.create(entry=entry, kind="ean", value="4006381333931")

        groups = self.report(report="duplicates")
        self.assertCountEqual([row["name"] for row in groups["barcode"]], ["Power drill", "Saw"])
        self.assertCountEqual([row["uuid"] for row in groups["similar"]], [str(drill.pk), str(typo.pk)])

    def test_expiring_includes_only_applicable_reminders_from_today_through_day_30(self):
        today = timezone.localdate()
        global_date = CategoryField.objects.create(inventory=self.inventory, label="Use by", field_type="date")
        local_date = CategoryField.objects.create(
            inventory=self.inventory, category=self.category, label="Service", field_type="date",
        )
        item = self.entry("Today", category=self.category)
        for day in (-1, 30, 1, 2, 0, 31):
            ArticleFieldValue.objects.create(
                entry=item if day in (0, 1) else self.entry(str(day), category=None if day == 2 else self.category),
                field=global_date if day == 0 else local_date,
                value=(today + timedelta(days=day)).isoformat(), notify_on_date=day != 1,
            )

        rows = self.report(report="expiring")["expiring"]
        self.assertEqual(
            [(row["name"], row["field_label"], row["date"]) for row in rows],
            [("Today", "Use by", today.isoformat()), ("30", "Service", (today + timedelta(days=30)).isoformat())],
        )

    def test_unused_excludes_recent_activity_and_active_loans(self):
        now = timezone.now()
        room = self.entry("Room", "area")
        box = self.entry("Kit", "box", parent=room)
        Loan.objects.create(entry=self.entry("Drill"), lent_by=self.user)
        for name, days in (("Sander", 1), ("Saw", 500)):
            returned = now - timedelta(days=days)
            Loan.objects.create(
                entry=self.entry(name), lent_by=self.user, lent_at=returned - timedelta(days=7), returned_at=returned,
            )
        ArticleAttachment.objects.create(entry=self.entry("Pump"), file="manual.pdf", original_name="manual.pdf")
        self.inventory.entries.update(updated_at=now - timedelta(days=500))
        self.inventory.entries.filter(pk=box.pk).update(updated_at=now - timedelta(days=900))
        self.entry("New saw")

        rows = self.report(report="unused")["unused"]
        self.assertCountEqual([row["name"] for row in rows], ["Kit", "Saw"])
        rows = self.report(report="unused", months=24)["unused"]
        self.assertEqual([row["name"] for row in rows], ["Kit"])
