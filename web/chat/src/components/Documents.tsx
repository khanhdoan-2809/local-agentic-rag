import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { type Schemas, api, read } from "@/api/client";
import { errorText } from "@/api/errors";
import { ErrorMessage } from "@/components/ErrorMessage";
import { formatNumber, timeAgo } from "@/lib/format";
import { Button } from "@shared/components/ui/button";

type Job = Schemas["JobResponse"];

const POLL_MS = 1000;

const isFinished = (job: Job | undefined) => job?.status === "done" || job?.status === "failed";

/** Indexing the documents, and the jobs that failed. For admins. */
export function Documents() {
  const client = useQueryClient();
  const [jobId, setJobId] = useState<string>();

  const start = useMutation({
    mutationFn: (failedJob?: Job) =>
      read(
        failedJob
          ? api.POST("/api/v1/failed-jobs/{job_id}/retry", {
              params: { path: { job_id: failedJob.id } },
            })
          : api.POST("/api/v1/ingest", { body: { relative_path: "." } }),
      ),
    onSuccess: (job) => {
      client.setQueryData(["job", job.id], job);
      setJobId(job.id);
      return client.invalidateQueries({ queryKey: ["failed-jobs"] });
    },
  });

  const job = useQuery({
    queryKey: ["job", jobId],
    enabled: jobId !== undefined,
    queryFn: () =>
      read(api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: jobId! } } })),
    refetchInterval: ({ state }) => (isFinished(state.data) ? false : POLL_MS),
  });

  const finished = isFinished(job.data);
  const busy = start.isPending || (jobId !== undefined && !finished && !job.isError);

  useEffect(() => {
    if (!finished) return;
    void client.invalidateQueries({ queryKey: ["status"] });
    void client.invalidateQueries({ queryKey: ["failed-jobs"] });
  }, [finished, client]);

  return (
    <section aria-label="Tài liệu" className="grid gap-3">
      <Button variant="outline" disabled={busy} onClick={() => start.mutate(undefined)}>
        Nạp tài liệu
      </Button>
      {start.error && <ErrorMessage error={start.error} />}
      {!start.error && job.error && <ErrorMessage error={job.error} />}
      {busy && (
        <p role="status" className="text-muted-foreground">
          {job.data?.status === "running" ? "Đang lập chỉ mục tài liệu…" : "Đang chờ tới lượt…"}
        </p>
      )}
      {finished && !busy && !start.error && <Result job={job.data!} />}
      <FailedJobs busy={busy} onRetry={(failedJob) => start.mutate(failedJob)} />
    </section>
  );
}

function Result({ job }: { job: Job }) {
  if (job.status === "failed") {
    return (
      <p role="alert" className="text-destructive wrap-anywhere">
        Nạp tài liệu thất bại: {job.error}
      </p>
    );
  }

  const { files = 0, chunks = 0, indexed_chunks_total: total = 0 } = job.result ?? {};

  return (
    <p role="status" className="text-success">
      {formatNumber(files)} tệp, {formatNumber(chunks)} đoạn (tổng cộng {formatNumber(total)})
    </p>
  );
}

function FailedJobs({ busy, onRetry }: { busy: boolean; onRetry: (job: Job) => void }) {
  const failed = useQuery({
    queryKey: ["failed-jobs"],
    queryFn: () => read(api.GET("/api/v1/failed-jobs")),
  });

  if (failed.error) {
    return (
      <p className="text-muted-foreground">
        Không xem được các lần nạp bị lỗi: {errorText(failed.error)}
      </p>
    );
  }

  const jobs = failed.data?.jobs ?? [];

  if (jobs.length === 0) return null;

  return (
    <details>
      <summary className="cursor-pointer">Lần nạp bị lỗi ({jobs.length})</summary>
      <ul className="mt-2 grid max-h-60 gap-3 overflow-y-auto">
        {jobs.map((job) => (
          <li key={job.id} className="grid justify-items-start gap-1 border-t pt-3">
            <span className="wrap-anywhere">
              {job.relative_path === "." ? "Cả thư mục data/documents" : job.relative_path}
            </span>
            <span className="text-muted-foreground text-xs wrap-anywhere">
              {job.finished_at && `${timeAgo(job.finished_at)} · `}
              {job.error}
            </span>
            <Button variant="outline" size="sm" disabled={busy} onClick={() => onRetry(job)}>
              Thử lại
            </Button>
          </li>
        ))}
      </ul>
    </details>
  );
}
