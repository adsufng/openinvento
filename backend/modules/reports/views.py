"""Read-only reports for a single inventory. Each group links back to its entries."""

from calendar import monthrange
from datetime import timedelta
from itertools import groupby
from operator import itemgetter

from django.db.models import F, Q
from django.db.models.functions import Trim
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from account_auth.authentication import StandardOrAPIKeyAuthMixin
from account_auth.models import InstanceSettings
from inventory.params import validate_inventory_uuid_param
from inventory.views import InventoryAccessMixin
from openinvento.api_errors import invalid_parameter, required_parameter

ENTRY_FIELDS = ("uuid", "name", "identifier", "type", "parent")


def incomplete(entries):
    # Gallery images count as photos too. A printed label is optional and has its own group.
    without_photo = (
        entries.filter(Q(image="") | Q(image__isnull=True), type__in=("article", "box"))
        .exclude(attachments__file__iregex=r"\.(jpe?g|png)$")
    )
    missing = {
        "photo": without_photo,
        "category": entries.filter(type="article", category__isnull=True),
        "location": entries.filter(type="article", parent__isnull=True),
        "label": entries.filter(label__isnull=True),
        # Custom fields have no required flag. The entry name itself is required.
        "name": entries.annotate(trimmed=Trim("name")).filter(trimmed=""),
    }
    return [{"reason": reason, "entries": list(rows.values(*ENTRY_FIELDS))} for reason, rows in missing.items()]


def similar_names(rows):
    # Index the first name of each group, not every pair of names in a category. Longer
    # names can also match after dropping one character (a typo or transposed letters).
    index = {}
    groups = []
    for row in rows:
        name = "".join(char for char in row["name"].casefold() if char.isalnum())
        if not name:
            continue
        keys = [name]
        if len(name) >= 6:
            keys.extend(name[:i] + name[i + 1:] for i in range(len(name)))
        group = next((index[key] for key in keys if key in index), None)
        if group is None:
            group = []
            groups.append(group)
            for key in keys:
                index[key] = group
        group.append({field: row[field] for field in ENTRY_FIELDS})
    return [group for group in groups if len(group) > 1]


def duplicates(entries):
    groups = []
    barcoded = (
        entries.filter(barcodes__isnull=False)
        .values(*ENTRY_FIELDS, barcode=F("barcodes__value"))
        .order_by("barcode", "name", "uuid")
    )
    for barcode, rows in groupby(barcoded.iterator(), itemgetter("barcode")):
        matches = [{field: row[field] for field in ENTRY_FIELDS} for row in rows]
        if barcode and len(matches) > 1:
            groups.append({"reason": "barcode", "value": barcode, "entries": matches})
    categorized = (
        entries.filter(category__inventory=F("inventory"))
        .order_by("category_id", "name", "uuid")
        .values(*ENTRY_FIELDS, "category_id", "category__name")
    )
    for (_, category), rows in groupby(categorized.iterator(), itemgetter("category_id", "category__name")):
        for group in similar_names(rows):
            groups.append({"reason": "similar", "value": category, "entries": group})
    return groups


def unused(entries, months, user):
    if months not in ("12", "24"):
        raise invalid_parameter("months", allowed=[12, 24])
    now = timezone.now()
    year = now.year - int(months) // 12
    cutoff = now.replace(year=year, day=min(now.day, monthrange(year, now.month)[1]))
    # Moves and stock edits save the entry. Attachments and loans don't. Until there is an
    # activity log, this can only estimate inactivity from the records visible to this user.
    candidates = entries.filter(type__in=("article", "box"), updated_at__lte=cutoff).exclude(
        attachments__created_at__gt=cutoff,
    )
    if "loans" in InstanceSettings.get_solo().enabled_modules:
        on_loan_or_returned_recently = entries.filter(
            Q(loans__returned_at__isnull=True) | Q(loans__returned_at__gt=cutoff), loans__lent_by=user,
        )
        candidates = candidates.exclude(pk__in=on_loan_or_returned_recently.values("pk"))
    rows = candidates.order_by("updated_at", "uuid").values(*ENTRY_FIELDS, "updated_at")
    return [{"reason": "unused", "entries": list(rows)}]


def expiring(entries):
    # As in date_field_sync, only current category and global fields trigger reminders.
    # Match actual ISO dates, not arbitrary JSON values that happen to sort between them.
    today = timezone.localdate()
    dates = [(today + timedelta(days=day)).isoformat() for day in range(31)]
    rows = (
        entries.filter(
            Q(field_values__field__category__isnull=True) | Q(field_values__field__category=F("category")),
            type="article",
            field_values__field__inventory=F("inventory"),
            field_values__field__field_type="date",
            field_values__notify_on_date=True,
            field_values__value__in=dates,
        )
        .order_by("field_values__value", "name", "uuid", "field_values__id")
        .values(
            *ENTRY_FIELDS,
            date=F("field_values__value"),
            field_id=F("field_values__field_id"),
            field_key=F("field_values__field__key"),
            field_label=F("field_values__field__label"),
        )
    )
    return [{"reason": "expiring", "entries": list(rows)}]


class ReportsView(StandardOrAPIKeyAuthMixin, InventoryAccessMixin, APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        params = request.query_params
        inventory = validate_inventory_uuid_param(params.get("inventory"))
        if not inventory:
            raise required_parameter("inventory")
        entries = self.get_inventory(request, inventory).entries.order_by("name", "uuid")
        report = params.get("report", "incomplete")
        if report == "unused":
            return Response(unused(entries, params.get("months", "12"), request.user))
        reports = {"incomplete": incomplete, "duplicates": duplicates, "expiring": expiring}
        if report not in reports:
            raise invalid_parameter("report")
        return Response(reports[report](entries))
