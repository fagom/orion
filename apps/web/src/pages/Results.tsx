import { DailyCharts } from "@/components/charts/DailyCharts";
import { Page } from "@/components/layout/Layout";

export function ResultsPage() {
  return (
    <Page title="Results">
      <DailyCharts />
    </Page>
  );
}
