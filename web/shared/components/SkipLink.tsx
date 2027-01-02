/** For the keyboard: past the menu. Out of sight until it has the focus. */
export function SkipLink({ to, children }: { to: string; children: string }) {
  return (
    <a
      href={`#${to}`}
      className="bg-primary text-primary-foreground fixed top-2 left-2 z-50 -translate-y-20 rounded-md px-4 py-2 font-medium focus:translate-y-0"
    >
      {children}
    </a>
  );
}
