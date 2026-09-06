"use client";

interface PaginationProps {
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
}

/**
 * Shared pagination control. Renders Prev / numbered pages (windowed to
 * at most 7 buttons) / Next. All labels are real counts derived from
 * `total` + `pageSize` — no placeholder numbers.
 */
export default function Pagination({ page, pageSize, total, onPageChange }: PaginationProps) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  if (totalPages <= 1) return null;

  const start = Math.max(1, Math.min(page - 3, totalPages - 6));
  const end = Math.min(totalPages, start + 6);
  const pages: number[] = [];
  for (let p = start; p <= end; p++) pages.push(p);

  const from = (page - 1) * pageSize + 1;
  const to = Math.min(page * pageSize, total);

  const btn =
    "rounded-lg px-3 py-1.5 text-xs font-medium transition-all disabled:opacity-40 ";
  const idle =
    "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:hover:bg-slate-700";
  const active = "bg-brand-600 text-white shadow-sm shadow-brand-500/25";

  return (
    <div className="flex flex-col gap-2 border-t border-slate-200 px-4 py-3 sm:flex-row sm:items-center sm:justify-between dark:border-slate-700">
      <p className="text-xs text-slate-500 dark:text-slate-400">
        Showing {total === 0 ? 0 : from}–{to} of {total.toLocaleString()}
      </p>
      <div className="flex items-center gap-1.5">
        <button
          onClick={() => onPageChange(page - 1)}
          disabled={page <= 1}
          className={btn + idle}
        >
          ← Prev
        </button>
        {start > 1 && (
          <>
            <button onClick={() => onPageChange(1)} className={btn + idle}>1</button>
            {start > 2 && <span className="px-1 text-xs text-slate-400">…</span>}
          </>
        )}
        {pages.map((p) => (
          <button
            key={p}
            onClick={() => onPageChange(p)}
            disabled={p === page}
            className={btn + (p === page ? active : idle)}
          >
            {p}
          </button>
        ))}
        {end < totalPages && (
          <>
            {end < totalPages - 1 && <span className="px-1 text-xs text-slate-400">…</span>}
            <button onClick={() => onPageChange(totalPages)} className={btn + idle}>
              {totalPages}
            </button>
          </>
        )}
        <button
          onClick={() => onPageChange(page + 1)}
          disabled={page >= totalPages}
          className={btn + idle}
        >
          Next →
        </button>
      </div>
    </div>
  );
}
