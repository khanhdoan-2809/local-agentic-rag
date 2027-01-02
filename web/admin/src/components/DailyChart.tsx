import { useState } from "react";

import { axisSteps, formatDay, formatNumber, formatShort } from "@/lib/format";

const HEIGHT = 200;
const MAX_BAR = 24;

/** One bar per day. The table below it has the same numbers. */
export function DailyChart({
  label,
  days,
}: {
  label: string;
  days: { day: string; value: number }[];
}) {
  const [shown, setShown] = useState<number>();
  const steps = axisSteps(Math.max(...days.map(({ value }) => value)));
  const top = steps.at(-1)!;
  const current = shown === undefined ? undefined : days[shown];

  return (
    <figure aria-label={label}>
      <figcaption className="h-6 tabular-nums" aria-live="polite">
        {current && (
          <>
            <strong>{formatNumber(current.value)}</strong>{" "}
            <span className="text-muted-foreground">{formatDay(current.day)}</span>
          </>
        )}
      </figcaption>
      <div className="flex gap-2">
        <div className="text-muted-foreground relative w-10 text-right text-xs tabular-nums" style={{ height: HEIGHT }}>
          {steps.map((step) => (
            <span key={step} className="absolute right-0 translate-y-1/2" style={{ bottom: `${(step / top) * 100}%` }}>
              {formatShort(step)}
            </span>
          ))}
        </div>
        <div className="relative min-w-0 flex-1" style={{ height: HEIGHT }}>
          {steps.map((step) => (
            <div key={step} className="absolute inset-x-0 border-t" style={{ bottom: `${(step / top) * 100}%` }} />
          ))}
          <div className="absolute inset-0 flex" onPointerLeave={() => setShown(undefined)}>
            {days.map(({ day, value }, index) => (
              <button
                key={day}
                type="button"
                tabIndex={index === (shown ?? days.length - 1) ? 0 : -1}
                aria-label={`${formatDay(day)}: ${formatNumber(value)}`}
                className="group flex h-full min-w-0 flex-1 items-end justify-center px-px"
                onPointerEnter={() => setShown(index)}
                onFocus={() => setShown(index)}
                onKeyDown={(event) => {
                  const next = { ArrowLeft: index - 1, ArrowRight: index + 1 }[event.key];
                  const buttons = event.currentTarget.parentElement?.children;
                  if (next !== undefined) (buttons?.[next] as HTMLElement | undefined)?.focus();
                }}
              >
                <span
                  className="bg-chart-1 w-full rounded-t-sm group-hover:opacity-75 group-focus:opacity-75"
                  style={{
                    height: `${(value / top) * 100}%`,
                    minHeight: value > 0 ? 2 : 0,
                    maxWidth: MAX_BAR,
                  }}
                />
              </button>
            ))}
          </div>
        </div>
      </div>
      <div className="text-muted-foreground mt-1 ml-12 flex justify-between text-xs">
        <span>{formatDay(days[0]!.day)}</span>
        {days.length > 1 && <span>{formatDay(days.at(-1)!.day)}</span>}
      </div>
    </figure>
  );
}
