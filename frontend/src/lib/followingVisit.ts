// When the current Following visit began, in this browser.
const FOLLOWING_SEEN_KEY = "pwc:following-last-seen";
// When the visit before it began: papers added since then are new throughout the current visit.
const FOLLOWING_NEW_SINCE_KEY = "pwc:following-new-since";
// Opening Following within this long of a visit's start continues that visit.
const FOLLOWING_VISIT_MS = 60 * 60 * 1000;

function readStored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStored(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Without storage the tab simply shows no badge.
  }
}

const visitOver = (seen: string, now: number) => now - Date.parse(seen) > FOLLOWING_VISIT_MS;

/** Papers added after this are new: the previous visit's start, or the current one's once it is over. */
export function readFollowingNewSince(now = Date.now()): string | null {
  const seen = readStored(FOLLOWING_SEEN_KEY);
  if (!seen) return null;
  return visitOver(seen, now) ? seen : readStored(FOLLOWING_NEW_SINCE_KEY);
}

/** Starts counting on the first visit, and a new Following visit once the current one is over. */
export function recordFollowingVisit(openedFollowing: boolean, now = Date.now()) {
  const seen = readStored(FOLLOWING_SEEN_KEY);
  if (seen && !(openedFollowing && visitOver(seen, now))) return;
  if (seen) writeStored(FOLLOWING_NEW_SINCE_KEY, seen);
  writeStored(FOLLOWING_SEEN_KEY, new Date(now).toISOString());
}
