import { useEffect, useLayoutEffect, type RefObject } from "react";

const MIN_BAND_WIDTH = 900;

function openHashTarget() {
  const target = window.location.hash
    ? document.getElementById(decodeURIComponent(window.location.hash.slice(1)))
    : null;
  if (!target) return;
  const details = target.closest("details");
  if (details) details.open = true;
  target.scrollIntoView();
}

/** Open and scroll to the hash target once the reference has rendered. */
export function useHashTarget(ready: boolean) {
  useEffect(() => {
    if (!ready) return;
    const frame = requestAnimationFrame(openHashTarget);
    window.addEventListener("hashchange", openHashTarget);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("hashchange", openHashTarget);
    };
  }, [ready]);
}

export function useHeaderBand(ref: RefObject<HTMLDivElement>) {
  useLayoutEffect(() => {
    const docs = ref.current;
    const header = document.querySelector<HTMLElement>(".app-header-inner");
    const nav = header?.querySelector<HTMLElement>(".nav");
    const search = header?.querySelector<HTMLElement>(".search-trigger");
    if (!docs || !header || !nav || !search) return;
    const align = () => {
      const left = nav.getBoundingClientRect().left;
      const searchBox = search.getBoundingClientRect();
      const right = document.documentElement.clientWidth - searchBox.left;
      const banded =
        searchBox.width > 0 &&
        searchBox.left - left >= MIN_BAND_WIDTH;
      docs.classList.toggle("api-docs-banded", banded);
      docs.style.setProperty("--api-band-left", `${left}px`);
      docs.style.setProperty("--api-band-right", `${right}px`);
    };
    const resizes = new ResizeObserver(align);
    const observeHeader = () => {
      resizes.disconnect();
      resizes.observe(document.documentElement);
      for (const child of header.children) resizes.observe(child);
      align();
    };
    observeHeader();
    const mutations = new MutationObserver(observeHeader);
    mutations.observe(header, { childList: true });
    return () => {
      resizes.disconnect();
      mutations.disconnect();
    };
  }, [ref]);
}
