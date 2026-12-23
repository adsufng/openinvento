import { ClipboardListIcon } from "lucide-react"

import { registerPage } from "@/slots/slot-manager"
import ReportsPage from "./ReportsPage"

registerPage({
  module: "reports",
  path: "reports",
  component: ReportsPage,
  titleKey: "modules.reports.name",
  sidebar: { icon: ClipboardListIcon },
})
