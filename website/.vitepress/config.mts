import { defineConfig } from "vitepress";

const repo = "https://github.com/fagom/orion";

export default defineConfig({
  title: "Orion",
  description:
    "An agent-run paper trading firm for Indian markets: rule-based setups, Claude agents as reviewers, a deterministic risk gate. Read-only via OpenAlgo.",
  base: "/orion/",
  lang: "en-IN",
  cleanUrls: true,
  lastUpdated: true,
  appearance: "dark",
  head: [
    ["link", { rel: "icon", type: "image/svg+xml", href: "/orion/favicon.svg" }],
    ["meta", { name: "theme-color", content: "#0b0f0e" }],
    ["meta", { property: "og:title", content: "Orion — an agent-run paper trading firm" }],
    ["meta", { property: "og:description", content: "Rule-based setups, LLM agents as reviewers, a hard risk gate, paper fills. Indian markets, read-only via OpenAlgo." }],
    ["meta", { property: "og:image", content: "https://fagom.github.io/orion/screenshots/overview.png" }],
  ],
  themeConfig: {
    logo: "/logo.png",
    siteTitle: "Orion",
    nav: [
      { text: "Guide", link: "/guide/introduction", activeMatch: "/guide/" },
      { text: "How it trades", link: "/firm/desks", activeMatch: "/firm/" },
      { text: "Dashboard", link: "/dashboard" },
      { text: "GitHub", link: repo },
    ],
    sidebar: [
      {
        text: "Getting started",
        items: [
          { text: "Introduction", link: "/guide/introduction" },
          { text: "Run it locally", link: "/guide/quickstart" },
          { text: "OpenAlgo (read-only)", link: "/guide/openalgo" },
          { text: "Deploy to a server", link: "/guide/deploy" },
        ],
      },
      {
        text: "How the firm trades",
        items: [
          { text: "Desks", link: "/firm/desks" },
          { text: "Options & the Strategist", link: "/firm/options" },
          { text: "The agents", link: "/firm/agents" },
          { text: "Life of a trade", link: "/firm/lifecycle" },
          { text: "Setups and exits", link: "/firm/setups" },
          { text: "Risk controls", link: "/firm/risk" },
          { text: "Long-term desk", link: "/firm/longterm" },
        ],
      },
      {
        text: "Data and research",
        items: [
          { text: "Market data recorder", link: "/firm/recorder" },
          { text: "Research and backtesting", link: "/firm/research" },
        ],
      },
      {
        text: "Using Orion",
        items: [
          { text: "Dashboard tour", link: "/dashboard" },
          { text: "Phone: app, widget, alerts", link: "/guide/phone" },
          { text: "Configuration", link: "/guide/configuration" },
          { text: "Project layout and tests", link: "/guide/development" },
        ],
      },
    ],
    socialLinks: [{ icon: "github", link: repo }],
    editLink: { pattern: `${repo}/edit/main/website/:path`, text: "Edit this page on GitHub" },
    search: { provider: "local" },
    outline: { level: [2, 3] },
    footer: {
      message: "Paper trading and research only. Not investment advice.",
      copyright: "Orion · built on OpenAlgo · design ideas from Paperclip",
    },
  },
});
