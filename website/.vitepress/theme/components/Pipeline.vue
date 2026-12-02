<script setup lang="ts">
// The path every intraday trade takes, as a horizontal flow on wide screens and a vertical one on phones.
const steps = [
  { n: "01", title: "Scan", body: "At each bar close, deterministic setups fire on the desk's watchlist and get a score." },
  { n: "02", title: "Pick the option", body: "Options desks only: the Options Strategist reads the chain's Greeks, decay and liquidity, and picks a strike or skips." },
  { n: "03", title: "Agent review", body: "The desk analyst approves, rejects or reduces. The CIO weighs in on escalation." },
  { n: "04", title: "Risk gate", body: "Hard rules have the final say: loss limits, caps, exposure, kill switch." },
  { n: "05", title: "Paper fill", body: "Filled at the next quote plus slippage, with Indian charges. Never sent to a broker." },
  { n: "06", title: "Manage & learn", body: "Stops, partials, trailing, square-off; then a post-mortem from the Journal agent." },
];
</script>

<template>
  <ol class="pipeline">
    <li v-for="s in steps" :key="s.n" class="step">
      <span class="num">{{ s.n }}</span>
      <h3>{{ s.title }}</h3>
      <p>{{ s.body }}</p>
    </li>
  </ol>
</template>

<style scoped>
.pipeline {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 12px;
  grid-template-columns: 1fr;
}
@media (min-width: 640px) {
  .pipeline { grid-template-columns: repeat(2, 1fr); }
}
@media (min-width: 960px) {
  .pipeline { grid-template-columns: repeat(3, 1fr); }
}
.step {
  position: relative;
  border: 1px solid var(--vp-c-divider);
  border-radius: 12px;
  padding: 18px 18px 16px;
  background: var(--vp-c-bg-soft);
  margin: 0;
}
.step::before {
  content: "";
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  border-radius: 12px 0 0 12px;
  background: var(--vp-c-brand-2);
  opacity: 0.8;
}
.num {
  font-family: var(--vp-font-family-mono);
  font-size: 12px;
  color: var(--vp-c-brand-1);
  letter-spacing: 0.08em;
}
h3 {
  margin: 4px 0 6px;
  font-size: 16px;
  font-weight: 650;
  color: var(--vp-c-text-1);
}
p {
  margin: 0;
  font-size: 14px;
  line-height: 1.55;
  color: var(--vp-c-text-2);
}
</style>
