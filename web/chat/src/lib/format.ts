const number = new Intl.NumberFormat("vi-VN");
const oneDigit = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const threeDigits = new Intl.NumberFormat("vi-VN", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
const ago = new Intl.RelativeTimeFormat("vi");

export const formatNumber = (value: number) => number.format(value);
export const formatSeconds = (value: number) => `${oneDigit.format(value)} giây`;
export const formatScore = (value: number) => threeDigits.format(value);

/** `timestamp` is in seconds, as in the API. */
export function timeAgo(timestamp: number, now = Date.now()): string {
  const minutes = Math.floor((now / 1000 - timestamp) / 60);

  if (minutes < 1) return "vừa xong";
  if (minutes < 60) return ago.format(-minutes, "minute");
  if (minutes < 24 * 60) return ago.format(-Math.floor(minutes / 60), "hour");
  return ago.format(-Math.floor(minutes / (24 * 60)), "day");
}

const AGES: [label: string, days: number][] = [
  ["Hôm nay", 0],
  ["Hôm qua", 1],
  ["7 ngày qua", 7],
  ["Cũ hơn", Infinity],
];

/** In the user's own days: one minute before midnight is yesterday. */
export function groupByAge<Item extends { updated_at: number }>(items: Item[], now = new Date()) {
  const midnight = new Date(now).setHours(0, 0, 0, 0);
  const daysAgo = ({ updated_at: time }: Item) =>
    Math.max(0, Math.ceil((midnight - time * 1000) / 86_400_000));

  return AGES.map(([label, days], index) => ({
    label,
    items: items.filter((item) => daysAgo(item) <= days && daysAgo(item) > (AGES[index - 1]?.[1] ?? -1)),
  })).filter((group) => group.items.length > 0);
}
