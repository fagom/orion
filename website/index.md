---
layout: home
title: Orion
titleTemplate: An agent-run paper trading firm for Indian markets

hero:
  name: Orion
  text: A trading firm run by agents, on paper.
  tagline: Rule-based setups on index, stock and MCX options, reviewed by Claude agents arranged like a firm, behind a deterministic risk gate. Read-only via your own OpenAlgo. Every decision is explained.
  image:
    src: /logo.png
    alt: Orion
  actions:
    - theme: brand
      text: Get started
      link: /guide/introduction
    - theme: alt
      text: How it trades
      link: /firm/lifecycle
    - theme: alt
      text: View on GitHub
      link: https://github.com/fagom/orion

features:
  - icon: 🔒
    title: Read-only by construction
    details: An explicit endpoint allowlist means Orion cannot place, modify or cancel an order. Every fill is simulated.
    link: /guide/openalgo
    linkText: How it uses OpenAlgo
  - icon: 🧠
    title: Agents with limits
    details: Desk analysts, a CIO, a risk officer and an Options Strategist. They can approve, reject or shrink a trade, never create or enlarge one.
    link: /firm/agents
    linkText: Meet the agents
  - icon: 📈
    title: Greeks-aware option buying
    details: Each signal becomes one lot of the option worth buying, chosen from the live chain by delta, decay, IV, spread and liquidity, or skipped.
    link: /firm/options
    linkText: Options & the Strategist
  - icon: 🛡️
    title: The risk gate decides
    details: Daily loss limits, exposure and premium caps, a kill switch and an account guard that halts the day if your real account bleeds.
    link: /firm/risk
    linkText: Risk controls
  - icon: 🧾
    title: Every decision explained
    details: Scanner reasoning, each agent's verdict, gate checks, the fill and the exact config versions, on one page.
    link: /dashboard
    linkText: Dashboard tour
  - icon: 🔬
    title: Research on recorded data
    details: Option chains and candles are recorded daily, so strategies can be replayed through the real engine and tested out of sample.
    link: /firm/research
    linkText: Research and backtesting
---

<div class="home-section">
  <h2>From signal to paper fill</h2>
  <p class="lead">Deterministic code proposes, agents review, hard rules decide. Every step is stored and shown.</p>
  <Pipeline />
</div>

<div class="home-section">
  <h2>The day at a glance</h2>
  <p class="lead">Every desk's trades and ideas on one timeline, the next scan, and what needs you. Works on a phone too.</p>
  <div class="home-shot"><img src="/screenshots/overview.png" alt="Orion's Overview page" /></div>
</div>

<p class="home-note">Orion is a research and paper-trading tool. Its results are simulations with modelled fills and charges, and small samples. Nothing here is investment advice.</p>
