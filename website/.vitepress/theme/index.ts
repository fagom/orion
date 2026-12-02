import DefaultTheme from "vitepress/theme";
import type { Theme } from "vitepress";
import { useRoute } from "vitepress";
import { nextTick, onMounted, watch } from "vue";
import mediumZoom, { type Zoom } from "medium-zoom";
import Pipeline from "./components/Pipeline.vue";
import "./custom.css";

let zoom: Zoom | null = null;

// Click any screenshot to view it full screen; click again, scroll or press Esc to close.
function attachZoom() {
  zoom?.detach();
  zoom = mediumZoom(".vp-doc img, .home-shot img", {
    background: "rgba(5, 8, 7, 0.92)",
    margin: 24,
  });
}

export default {
  extends: DefaultTheme,
  enhanceApp({ app }) {
    app.component("Pipeline", Pipeline);
  },
  setup() {
    const route = useRoute();
    onMounted(attachZoom);
    watch(() => route.path, () => nextTick(attachZoom));
  },
} satisfies Theme;
