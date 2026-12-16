"use client";

import { useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, XCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/Card";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import type { LogProblem } from "@/hooks/use-health";
import { statusBg, statusColor, timeAgo } from "./status-helpers";

const FLAGS = {
  error: { label: "Error", status: "unhealthy", icon: XCircle },
  warning: { label: "Warning", status: "degraded", icon: AlertTriangle },
} as const;

/** "structflo_ner_llm_provider_unsupported" reads better with spaces. */
const readable = (event: string) =>
  /^[\w.]+$/.test(event) ? event.replace(/[_.]+/g, " ") : event;

function ProblemRow({ problem }: { problem: LogProblem }) {
  const [expanded, setExpanded] = useState(false);
  const flag = FLAGS[problem.level];
  const Chevron = expanded ? ChevronDown : ChevronRight;

  return (
    <div className="border-b border-border-default last:border-b-0">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-surface-sunken"
      >
        <span
          className={`flex w-24 shrink-0 items-center gap-1 rounded border px-2 py-0.5 text-xs font-medium ${statusBg(flag.status)} ${statusColor(flag.status)}`}
        >
          <flag.icon className="h-3 w-3" />
          {flag.label}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-text-primary">
            {readable(problem.event)}
          </span>
          <span className="block truncate text-xs text-text-muted">
            {problem.service}
            {problem.summary && ` · ${problem.summary}`}
          </span>
        </span>
        {problem.count > 1 && (
          <Badge className="shrink-0 bg-surface-sunken text-text-muted">×{problem.count}</Badge>
        )}
        <span className="w-16 shrink-0 text-right text-xs text-text-muted">
          {timeAgo(problem.last_seen)}
        </span>
        <Chevron className="h-4 w-4 shrink-0 text-text-muted" />
      </button>
      {expanded && (
        <div className="space-y-2 px-4 pb-3 text-xs text-text-muted">
          <p>
            <span className="font-mono">{problem.event}</span> on {problem.host} · first seen{" "}
            {new Date(problem.first_seen).toLocaleString()} · last seen{" "}
            {new Date(problem.last_seen).toLocaleString()}
          </p>
          {problem.details && (
            <pre className="max-h-80 overflow-auto rounded bg-surface-sunken p-3 font-mono whitespace-pre-wrap break-words text-text-secondary">
              {problem.details}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

export function ProblemsSection({ problems }: { problems: LogProblem[] }) {
  const [level, setLevel] = useState<"all" | LogProblem["level"]>("all");
  const count = (l: LogProblem["level"]) => problems.filter((p) => p.level === l).length;
  const shown = level === "all" ? problems : problems.filter((p) => p.level === level);

  return (
    <Card padding={false}>
      <div className="px-4 pt-4 pb-2">
        <CardHeader
          title="Warnings & Errors"
          action={
            <ToggleGroup
              type="single"
              variant="outline"
              size="sm"
              value={level}
              onValueChange={(v) => v && setLevel(v as typeof level)}
            >
              <ToggleGroupItem value="all">All ({problems.length})</ToggleGroupItem>
              <ToggleGroupItem value="error">Errors ({count("error")})</ToggleGroupItem>
              <ToggleGroupItem value="warning">Warnings ({count("warning")})</ToggleGroupItem>
            </ToggleGroup>
          }
        />
        <p className="text-xs text-text-muted">
          From the API and all workers, for the whole deployment. Each is kept for 7 days after it
          was last seen.
        </p>
      </div>
      <div className="max-h-[32rem] overflow-y-auto">
        {shown.length === 0 ? (
          <p className="py-6 text-center text-sm text-text-muted">Nothing logged.</p>
        ) : (
          shown.map((p) => <ProblemRow key={p.id} problem={p} />)
        )}
      </div>
    </Card>
  );
}
