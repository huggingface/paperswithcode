import { describe, expect, it } from "vitest";

import type { Conference, ConferenceDeadline } from "@/lib/api/catalog.types";
import { conferenceLocation, deadlineCalendarEvent, googleCalendarUrl, icsText } from "@/lib/deadlines";

const conf = {
  name: "Neural Information Processing Systems",
  short_name: "NeurIPS 2027",
  city: "Vancouver",
  country: "Canada",
  url: "https://neurips.cc",
} as Conference;
const deadline = { deadline_at: "2027-05-15T23:59:00Z", label: "Abstract" } as ConferenceDeadline;

describe("deadline calendar export", () => {
  it("uses the venue, else the city and country", () => {
    expect(conferenceLocation(conf)).toBe("Vancouver, Canada");
    expect(conferenceLocation({ ...conf, venue: "Convention Centre" })).toBe("Convention Centre");
  });

  it("builds a one-hour event and serializes it", () => {
    const event = deadlineCalendarEvent(conf, deadline);
    expect(event.title).toBe("NeurIPS 2027 Abstract");
    expect(event.end.getTime() - event.start.getTime()).toBe(3_600_000);
    expect(event.fileName).toBe("neurips-2027-deadline.ics");
    expect(googleCalendarUrl(event)).toContain("&dates=20270515T235900Z/20270516T005900Z");
    const ics = icsText(event);
    expect(ics).toContain("URL:https://neurips.cc");
    expect(ics).toContain("LOCATION:Vancouver, Canada");
    expect(ics).toContain("DESCRIPTION:Abstract for Neural Information Processing Systems\\nLocation: Vancouver, Canada\\nWebsite: https://neurips.cc");
  });
});
