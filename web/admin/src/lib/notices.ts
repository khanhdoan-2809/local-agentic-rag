const SHOWN_MS = 5_000;

let current: string | undefined;
let timer: number | undefined;
const listeners = new Set<() => void>();

function show(text: string | undefined) {
  current = text;
  window.clearTimeout(timer);
  listeners.forEach((listener) => listener());
}

/** Say in the corner that something worked. Errors stay where they happened. */
export function notify(text: string) {
  show(text);
  timer = window.setTimeout(() => show(undefined), SHOWN_MS);
}

export const closeNotice = () => show(undefined);
export const notice = () => current;

export function onNotice(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}
