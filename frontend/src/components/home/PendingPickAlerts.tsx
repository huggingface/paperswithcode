import React from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import type { PendingPicks } from "@/hooks/useSavePendingPicks";
import { isConflict, readPendingTopicFollows } from "@/lib/researchTopic";

const ErrorAlert: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <Alert variant="destructive" className="mb-4">
    <AlertDescription>{children}</AlertDescription>
  </Alert>
);

/** Failures saving what a guest picked before signing in, each with a retry where one can help. */
export const PendingPickAlerts: React.FC<{ picks: PendingPicks }> = ({ picks: { topic, followPicks, topicFollows } }) => (
  <>
    {topic.isError && topic.variables && (
      <ErrorAlert>
        {isConflict(topic.error) ? <>Could not follow “{topic.variables.text}”: {topic.error.message}.</>
          : <>Could not follow “{topic.variables.text}”. <button type="button" onClick={() => topic.mutate(topic.variables)}>Try again</button></>}
      </ErrorAlert>
    )}
    {followPicks.isError && followPicks.variables && (
      <ErrorAlert>
        Could not follow {followPicks.variables.map((pick) => pick.name).join(", ")}. <button type="button" onClick={() => followPicks.mutate(followPicks.variables)}>Try again</button>
      </ErrorAlert>
    )}
    {topicFollows.isError && (
      <ErrorAlert>
        {isConflict(topicFollows.error) ? <>Could not follow the popular topics you picked: {topicFollows.error.message}.</>
          : <>Could not follow the popular topics you picked. <button type="button" onClick={() => topicFollows.mutate(readPendingTopicFollows())}>Try again</button></>}
      </ErrorAlert>
    )}
  </>
);
