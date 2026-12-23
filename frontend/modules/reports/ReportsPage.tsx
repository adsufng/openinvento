import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { Link, useSearchParams } from "react-router"
import { ArrowRight } from "lucide-react"

import { Button } from "@/components/ui/button"
import { useSelectedInventory } from "@/hooks/use-selected-inventory"
import BaseScreen from "@/layouts/BaseScreen"
import { fetchData } from "@/utils/api/base"
import type { InventoryEntry } from "@/utils/api/inventory"
import { getCategoryLabel, getFieldLabel } from "@/utils/i18n-labels"

const reports = ["incomplete", "duplicates", "unused", "expiring"]

type Entry = Pick<InventoryEntry, "uuid" | "name" | "identifier" | "type" | "parent"> & {
  updated_at?: string
  date?: string
  field_id?: string
  field_key?: string
  field_label?: string
}

type Group = { reason: string; value?: string; entries: Entry[] }

function entryPath(entry: Entry) {
  switch (entry.type) {
    case "article": return `/app/articles/${entry.uuid}`
    case "box": return `/app/boxes/${entry.uuid}`
    case "area": return `/app/areas/${entry.uuid}`
    case "shelf": return `/app/areas/${entry.parent}`
  }
}

export default function ReportsPage() {
  const { t } = useTranslation()
  const { selectedInventory } = useSelectedInventory()
  const [params, setParams] = useSearchParams()
  const report = reports.find((name) => name === params.get("report")) ?? "incomplete"
  const months = params.get("months") === "24" ? "24" : "12"
  const query = new URLSearchParams({ inventory: selectedInventory?.uuid ?? "", report })
  if (report === "unused") query.set("months", months)

  return (
    <BaseScreen title={t("modules.reports.name")} description={selectedInventory?.name}>
      <div className="mb-4 flex flex-wrap gap-2">
        {reports.map((name) => (
          <Button key={name} variant={report === name ? "default" : "outline"}
            aria-pressed={report === name} onClick={() => setParams({ report: name })}>
            {t(`modules.reports.${name}`)}
          </Button>
        ))}
      </div>
      {report === "unused" && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
          {["12", "24"].map((period) => (
            <Button key={period} size="sm" variant={months === period ? "secondary" : "outline"}
              aria-pressed={months === period} onClick={() => setParams({ report, months: period })}>
              {t("modules.reports.months", { months: period })}
            </Button>
          ))}
          <p>{t("modules.reports.estimate")}</p>
        </div>
      )}
      {selectedInventory ? (
        <Results key={query.toString()} query={query.toString()} />
      ) : (
        <p className="text-sm text-muted-foreground">{t("search.noInventory")}</p>
      )}
    </BaseScreen>
  )
}

function Results({ query }: { query: string }) {
  const { t, i18n } = useTranslation()
  const [groups, setGroups] = useState<Group[] | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    fetchData<Group[]>(`/api/reports/?${query}`, { signal: controller.signal })
      .then(setGroups)
      .catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [query])

  if (failed) return <p role="alert" className="text-sm text-destructive">{t("modules.reports.error")}</p>
  if (!groups) return <p role="status" className="text-sm text-muted-foreground">{t("modules.reports.loading")}</p>
  if (!groups.some((group) => group.entries.length)) {
    return <p className="text-sm text-muted-foreground">{t("modules.reports.empty")}</p>
  }

  return (
    <div className="grid gap-4">
      {groups.map(({ reason, value, entries }) => (
        <details key={`${reason}-${value}-${entries[0]?.uuid}`} open={groups.length === 1 || !!value}
          className="min-w-0 rounded-xl border bg-card">
          <summary className="cursor-pointer p-4 font-medium wrap-anywhere">
            {t(`modules.reports.reasons.${reason}`)}
            {value && ` · ${reason === "similar" ? getCategoryLabel(value) : value}`} ({entries.length})
          </summary>
          {entries.length > 0 && (
            <Link to="/app/codemanagement" state={{ selectedEntryIds: entries.map((entry) => entry.uuid) }}
              className="mb-3 inline-flex items-center gap-2 px-4 text-sm underline">
              {t("manageCodes.title")} <ArrowRight className="size-4" />
            </Link>
          )}
          <ul className="divide-y">
            {entries.map((entry) => (
              <li key={`${entry.uuid}-${entry.field_id ?? ""}`}>
                <Link to={entryPath(entry)} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm hover:bg-muted">
                  <span className="min-w-0 wrap-anywhere">
                    <span className="font-medium">{entry.name || entry.identifier}</span>
                    <span className="block text-xs text-muted-foreground">{t(`dashboard.types.${entry.type}`)} · {entry.identifier}</span>
                  </span>
                  {entry.updated_at && t("modules.reports.updated", { date: new Date(entry.updated_at).toLocaleDateString(i18n.language) })}
                  {entry.date && entry.field_label && (
                    <span className="wrap-anywhere">
                      {getFieldLabel({ key: entry.field_key ?? "", label: entry.field_label })} · {" "}
                      <time dateTime={entry.date}>{new Date(`${entry.date}T00:00:00`).toLocaleDateString(i18n.language)}</time>
                    </span>
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </details>
      ))}
    </div>
  )
}
