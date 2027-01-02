const dateTime = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeStyle: "short" });
const day = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeZone: "UTC" });
const whole = new Intl.NumberFormat("en-US");
const short = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });

export const formatDateTime = (iso: string) => dateTime.format(new Date(iso));
export const formatDay = (iso: string) => day.format(new Date(`${iso}T00:00:00Z`));
export const formatNumber = (value: number) => whole.format(value);
export const formatShort = (value: number) => (value < 10_000 ? whole : short).format(value);

export const plural = (count: number, one: string, many = `${one}s`) =>
  `${formatNumber(count)} ${count === 1 ? one : many}`;

/** "USER_ROLE_CHANGED" and "ended_by_admin": as a sentence. */
export function words(name: string): string {
  const text = name.replaceAll("_", " ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const BROWSERS = {
  Edge: /Edg/,
  Opera: /OPR/,
  Firefox: /Firefox|FxiOS/,
  Chrome: /Chrome|CriOS/,
  Safari: /Safari/,
};
const SYSTEMS = {
  Android: /Android/,
  iOS: /iPhone|iPad/,
  Windows: /Windows/,
  macOS: /Mac OS X/,
  Linux: /Linux/,
};

/** "Chrome on Windows". The order counts: Edge also calls itself Chrome and Safari. */
export function browserName(userAgent: string): string {
  const find = (names: Record<string, RegExp>) =>
    Object.keys(names).find((name) => names[name]!.test(userAgent));
  const browser = find(BROWSERS);
  const system = find(SYSTEMS);

  return browser && system ? `${browser} on ${system}` : userAgent;
}

export const isFuture = (iso: string | null) => iso !== null && new Date(iso) > new Date();

/** Midnight here on this date, `days` later, for the API. */
export function localMidnight(date: string, days = 0): string {
  const at = new Date(`${date}T00:00:00`);
  at.setDate(at.getDate() + days);
  return at.toISOString();
}

/** The first of the last `count` days, today included. The API counts days in UTC. */
export const firstOfLastDays = (count: number, now = Date.now()) =>
  new Date(now - (count - 1) * 86_400_000).toISOString().slice(0, 10);

/** Round steps from 0 to at least `highest`. */
export function axisSteps(highest: number): number[] {
  const rough = Math.max(highest, 1) / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(1, power * ([1, 2, 5, 10].find((n) => n * power >= rough) ?? 10));
  const count = Math.ceil(Math.max(highest, 1) / step);
  return Array.from({ length: count + 1 }, (_, index) => index * step);
}
