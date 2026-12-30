/** Exchange sessions and candle boundaries for the charts. Times are IST; market holidays aren't known here. */
const MIN = 60_000;
const DAY = 86_400_000;
const IST_MS = 330 * MIN;

/** Minutes per intraday bar, as the server builds them (services/firm/orion/api/charts.py). */
const MINUTES: Record<string, number> = { "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240 };

const nyHour = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", hourCycle: "h23" });
/** MCX closes at 23:30 while the US is on daylight time and 23:55 otherwise. */
const usDaylightTime = (day: number) => Number(nyHour.format(day * DAY + 17 * 60 * MIN)) === 13;

/** Session open and close on an IST day (days since 1970), in minutes after midnight IST. */
function session(exchange: string, day: number): [number, number] {
  if (exchange === "CRYPTO") return [330, 330 + 1440]; // around the clock; days turn over at 00:00 UTC
  if (exchange === "MCX") return [540, usDaylightTime(day) ? 1410 : 1435];
  return [555, 930];
}

/** Is the exchange's regular session running now? */
export function sessionOpen(exchange: string, now = Date.now()): boolean {
  if (exchange === "CRYPTO") return true;
  const t = now + IST_MS;
  const day = Math.floor(t / DAY);
  const dow = new Date(t).getUTCDay();
  const [open, close] = session(exchange, day);
  const m = (t - day * DAY) / MIN;
  return dow !== 0 && dow !== 6 && m >= open && m < close;
}

/** When the bar being built now closes (ms), or null while the market is closed. The day's last bar ends with the
 *  session; weekly and monthly bars end with the period's last weekday session. */
export function barClose(exchange: string, interval: string, now = Date.now()): number | null {
  if (!sessionOpen(exchange, now)) return null;
  const crypto = exchange === "CRYPTO";
  const shift = crypto ? 0 : IST_MS; // crypto bars follow UTC
  const t = now + shift;
  const day = Math.floor(t / DAY);
  const [open, close] = crypto ? [0, 1440] : session(exchange, day);
  const minutes = MINUTES[interval];
  if (minutes) {
    const start = day * DAY + open * MIN;
    const next = start + (Math.floor((t - start) / (minutes * MIN)) + 1) * minutes * MIN;
    return Math.min(next, day * DAY + close * MIN) - shift;
  }
  let last = day;
  if (interval === "W") last = day + (crypto ? 6 : 4) - ((day + 3) % 7); // Monday = 0
  else if (interval === "M") {
    const d = new Date(t);
    last = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0) / DAY;
    if (!crypto) while ([0, 6].includes(new Date(last * DAY).getUTCDay())) last--;
  }
  return last * DAY + (crypto ? 1440 : session(exchange, last)[1]) * MIN - shift;
}

/** "04:32", "1:04:32" from an hour up, "2d 04h" from a day up. */
export function barCountdown(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  const two = (n: number) => String(n).padStart(2, "0");
  if (s >= 86_400) return `${Math.floor(s / 86_400)}d ${two(Math.floor((s % 86_400) / 3600))}h`;
  const mmss = `${two(Math.floor((s % 3600) / 60))}:${two(s % 60)}`;
  return s >= 3600 ? `${Math.floor(s / 3600)}:${mmss}` : mmss;
}
