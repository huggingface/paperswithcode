/** A catalog entity's route segment: its slug when it has one, else its id. */
type RouteRef = string | number | { slug?: string | null; id: string | number };

const segment = (ref: RouteRef): string | number =>
  typeof ref === "object" ? ref.slug || ref.id : ref;

export const taskPath = (ref: RouteRef): string => `/tasks/${segment(ref)}`;

export const methodPath = (ref: RouteRef): string => `/methods/${segment(ref)}`;

/** A benchmark leaderboard, optionally scoped to a task and highlighting one evaluation. */
export function benchmarkPath(
  ref: RouteRef,
  context: { task?: string | null; eval?: string | number | null } = {},
): string {
  const query = new URLSearchParams();
  if (context.task) query.set("task", context.task);
  if (context.eval != null) query.set("eval", String(context.eval));
  const search = query.toString();
  return `/benchmark/${segment(ref)}${search ? `?${search}` : ""}`;
}
