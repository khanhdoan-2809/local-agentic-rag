import type { ReactNode } from "react";

import { Card } from "./ui/card";

/** One card in the middle, for the pages before the login. */
export function SmallPage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <Card className="w-full max-w-sm p-6">
        <h1 className="mb-5 text-xl font-semibold">{title}</h1>
        {children}
      </Card>
    </main>
  );
}
