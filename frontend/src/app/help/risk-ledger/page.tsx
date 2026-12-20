import React from "react";
import { HelpGuideLayout } from "@/components/HelpGuideLayout";
import { HELP_GUIDES } from "@/lib/helpGuidesData";

export default function HelpRiskLedgerPage() {
  return <HelpGuideLayout guide={HELP_GUIDES["risk-ledger"]} />;
}
