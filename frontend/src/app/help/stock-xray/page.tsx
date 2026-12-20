import React from "react";
import { HelpGuideLayout } from "@/components/HelpGuideLayout";
import { HELP_GUIDES } from "@/lib/helpGuidesData";

export default function HelpStockXRayPage() {
  return <HelpGuideLayout guide={HELP_GUIDES["stock-xray"]} />;
}
