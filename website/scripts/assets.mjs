// Copy the repo's screenshots, app icon and the app's fonts into the site, so the PNGs live in one place (docs/screenshots).
import { cpSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const repo = join(site, "..");
mkdirSync(join(site, "public"), { recursive: true });
cpSync(join(repo, "docs/screenshots"), join(site, "public/screenshots"), { recursive: true });
cpSync(join(repo, "apps/web/public/icon-512.png"), join(site, "public/logo.png"));
cpSync(join(repo, "apps/web/public/favicon.svg"), join(site, "public/favicon.svg"));
cpSync(join(repo, "apps/web/public/fonts"), join(site, ".vitepress/theme/fonts"), { recursive: true });
