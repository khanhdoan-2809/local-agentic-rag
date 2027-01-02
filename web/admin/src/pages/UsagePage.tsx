import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { type Schemas, api, read } from "@/api/client";
import { DailyChart } from "@/components/DailyChart";
import { DateFilter } from "@/components/DateFilter";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PageTitle } from "@/components/Layout";
import { Loading } from "@/components/PagedTable";
import { UserFilter } from "@/components/UserFilter";
import { Table, Td, Th } from "@/components/ui/table";
import { firstOfLastDays, formatDay, formatNumber, formatShort, plural } from "@/lib/format";
import { type Filters, useFilters } from "@/lib/useFilters";
import { Button } from "@shared/components/ui/button";
import { Card } from "@shared/components/ui/card";
import { NativeSelect } from "@shared/components/ui/input";

type Numbers = Schemas["UsageNumbers"];
type Measure = keyof Numbers;

const MEASURES: Partial<Record<Measure, string>> = {
  chats: "Chats",
  failed_chats: "Failed chats",
  cache_hits: "Answers from the cache",
  llm_calls: "Model calls",
  input_tokens: "Input tokens",
  output_tokens: "Output tokens",
};
const measures = Object.entries(MEASURES) as [Measure, string][];

export function UsagePage() {
  const filters = useFilters();
  const query = {
    from: filters.get("from"),
    to: filters.get("to"),
    user_id: filters.get("user_id"),
  };
  const usage = useQuery({
    queryKey: ["usage", query],
    queryFn: () => read(api.GET("/api/v1/admin/usage", { params: { query } })),
    placeholderData: keepPreviousData,
  });
  const days = usage.data?.days;
  const asked = filters.get("measure") as Measure;
  const measure = MEASURES[asked] ? asked : "chats";

  return (
    <>
      <PageTitle>Usage</PageTitle>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <QuickRanges filters={filters} />
        <DateFilter
          label="From"
          value={query.from ?? days?.[0]?.day}
          max={query.to}
          onChange={(day) => filters.set({ from: day })}
        />
        <DateFilter
          label="To"
          value={query.to ?? days?.at(-1)?.day}
          min={query.from}
          onChange={(day) => filters.set({ to: day })}
        />
        <UserFilter
          label="User"
          userId={query.user_id}
          onChange={(id) => filters.set({ user_id: id })}
        />
      </div>
      {usage.isPending && <Loading />}
      {usage.isError && <ErrorMessage error={usage.error} />}
      {usage.data && (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-5" aria-busy={usage.isPlaceholderData}>
          <Totals total={usage.data.total} />
          <Card
            title={`${MEASURES[measure]} per day`}
            actions={
              <NativeSelect
                aria-label="Shown in the chart"
                value={measure}
                onChange={(event) => filters.set({ measure: event.target.value })}
              >
                {measures.map(([name, label]) => (
                  <option key={name} value={name}>
                    {label}
                  </option>
                ))}
              </NativeSelect>
            }
          >
            {usage.data.total.chats === 0 ? (
              <p className="text-muted-foreground py-10 text-center">No chats in these days.</p>
            ) : (
              <>
                <DailyChart
                  label={`${MEASURES[measure]} per day`}
                  days={usage.data.days.map((day) => ({ day: day.day, value: day[measure] }))}
                />
                <DaysTable days={usage.data.days} />
              </>
            )}
            <p className="text-muted-foreground mt-3 text-xs">Days start at midnight UTC.</p>
          </Card>
        </div>
      )}
    </>
  );
}

/** 30 days is what the API gives when nobody asks for a day. */
function QuickRanges({ filters }: { filters: Filters }) {
  const from = filters.get("from") ?? firstOfLastDays(30);

  return (
    <div role="group" aria-label="Period" className="flex gap-1">
      {[7, 30, 90].map((count) => {
        const first = firstOfLastDays(count);

        return (
          <Button
            key={count}
            variant="outline"
            className="aria-pressed:border-primary aria-pressed:text-primary px-3"
            aria-pressed={from === first && !filters.get("to")}
            onClick={() => filters.set({ from: first, to: undefined })}
          >
            {count} days
          </Button>
        );
      })}
    </div>
  );
}

function Totals({ total }: { total: Numbers }) {
  return (
    <div>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {measures.map(([name, label]) => (
          <div key={name} className="bg-card rounded-lg border px-4 py-3">
            <dt className="text-muted-foreground text-xs">{label}</dt>
            <dd className="mt-1 text-2xl font-semibold" title={formatNumber(total[name])}>
              {formatShort(total[name])}
            </dd>
          </div>
        ))}
      </dl>
      {total.chats_without_token_count > 0 && (
        <p className="text-warning mt-2">
          The token numbers are too low: the model didn't report them for{" "}
          {plural(total.chats_without_token_count, "chat")}.
        </p>
      )}
    </div>
  );
}

function DaysTable({ days }: { days: Schemas["UsageDay"][] }) {
  return (
    <details className="mt-3">
      <summary className="text-primary cursor-pointer">Show as a table</summary>
      <Table className="mt-2 tabular-nums">
        <thead>
          <tr>
            <Th>Day</Th>
            {measures.map(([name, label]) => (
              <Th key={name} className="text-right">
                {label}
              </Th>
            ))}
          </tr>
        </thead>
        <tbody>
          {days.toReversed().map((day) => (
            <tr key={day.day}>
              <Td className="whitespace-nowrap">{formatDay(day.day)}</Td>
              {measures.map(([name]) => (
                <Td key={name} className="text-right">
                  {formatNumber(day[name])}
                </Td>
              ))}
            </tr>
          ))}
        </tbody>
      </Table>
    </details>
  );
}
