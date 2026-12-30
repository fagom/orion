import "./index.css";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router-dom";

import { Layout } from "@/components/layout/Layout";
import { AuthGate } from "@/pages/Auth";
import { ActivityPage } from "@/pages/Activity";
import { AgentDetailPage, AgentsPage } from "@/pages/Agents";
import { ConfigEntityPage, ConfigIndexPage, ConfigKindPage } from "@/pages/Config";
import { Dashboard } from "@/pages/Dashboard";
import { DeskDetailPage, DesksPage } from "@/pages/Desks";
import { JournalPage } from "@/pages/Journal";
import { LivePage } from "@/pages/Live";
import { OrgPage } from "@/pages/Org";
import { PortfolioPage } from "@/pages/Portfolio";
import { TrendPage } from "@/pages/Trend";
import { CryptoPage } from "@/pages/Crypto";
import { SwingPage } from "@/pages/Swing";
import { ExpiriesPage } from "@/pages/Expiries";
import { ChartsPage } from "@/pages/Charts";
import { InboxPage } from "@/pages/Inbox";
import { WidgetPage } from "@/pages/Widget";
import { AlertsPage } from "@/pages/Alerts";
import { registerServiceWorker } from "@/lib/push";
import {
  CostsPage,
  DecisionDetailPage,
  DecisionsPage,
  FloorPage,
  PositionsPage,
  RoutinesPage,
  StrategiesPage,
} from "@/pages/Trading";
import { ResearchPage } from "@/pages/Research";
import { ResultsPage } from "@/pages/Results";
import { ScanPage } from "@/pages/Scan";
import { TodayPage } from "@/pages/Today";

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, retry: 1, refetchOnWindowFocus: true } },
});

const router = createBrowserRouter([
  {
    element: (
      <AuthGate>
        <Layout />
      </AuthGate>
    ),
    children: [
      { path: "/", element: <TodayPage /> },
      { path: "/dashboard", element: <Dashboard /> },
      { path: "/results", element: <ResultsPage /> },
      { path: "/inbox", element: <InboxPage /> },
      { path: "/live", element: <LivePage /> },
      { path: "/charts", element: <ChartsPage /> },
      { path: "/floor", element: <FloorPage /> },
      { path: "/decisions", element: <DecisionsPage /> },
      { path: "/decisions/:id", element: <DecisionDetailPage /> },
      { path: "/scans/:id", element: <ScanPage /> },
      { path: "/positions", element: <PositionsPage /> },
      { path: "/portfolio", element: <PortfolioPage /> },
      { path: "/trend", element: <TrendPage /> },
      { path: "/crypto", element: <CryptoPage /> },
      { path: "/swing", element: <SwingPage /> },
      { path: "/expiries", element: <ExpiriesPage /> },
      { path: "/journal", element: <JournalPage /> },
      { path: "/routines", element: <RoutinesPage /> },
      { path: "/strategies", element: <StrategiesPage /> },
      { path: "/research", element: <ResearchPage /> },
      { path: "/costs", element: <CostsPage /> },
      { path: "/widget", element: <WidgetPage /> },
      { path: "/alerts", element: <AlertsPage /> },
      { path: "/agents", element: <AgentsPage /> },
      { path: "/agents/:key", element: <AgentDetailPage /> },
      { path: "/org", element: <OrgPage /> },
      { path: "/desks", element: <DesksPage /> },
      { path: "/desks/:key", element: <DeskDetailPage /> },
      { path: "/config", element: <ConfigIndexPage /> },
      { path: "/config/:kind", element: <ConfigKindPage /> },
      { path: "/config/:kind/:key", element: <ConfigEntityPage /> },
      { path: "/settings", element: <ConfigIndexPage only={["system"]} /> },
      { path: "/activity", element: <ActivityPage /> },
    ],
  },
]);

registerServiceWorker();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
