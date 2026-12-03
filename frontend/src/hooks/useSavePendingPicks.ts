import { useEffect, useRef } from "react";
import {
  clearPendingTopic,
  readPendingFollows,
  readPendingTopic,
  readPendingTopicFollows,
  useFollowTopics,
  useResearchFollows,
  useResearchTopics,
  useSaveFollows,
  useSaveTopic,
} from "@/lib/researchTopic";

/**
 * Saves what a guest picked in the feed pop-up before signing in: the topic they submitted, the
 * tasks and methods they followed, and the popular topics they picked. Each stays stashed until
 * its save succeeds.
 */
export function useSavePendingPicks(
  signedIn: boolean,
  topics: ReturnType<typeof useResearchTopics>,
  follows: ReturnType<typeof useResearchFollows>,
) {
  const topic = useSaveTopic();
  const { mutate: saveTopic } = topic;
  const topicStarted = useRef(false);
  useEffect(() => {
    const pending = readPendingTopic();
    if (!signedIn || !topics.isSuccess || !pending || topicStarted.current) return;
    topicStarted.current = true;
    if (topics.data.some((saved) => saved.text === pending)) clearPendingTopic();
    else saveTopic({ text: pending });
  }, [signedIn, topics.isSuccess, topics.data, saveTopic]);

  const followPicks = useSaveFollows();
  const { mutate: saveFollows } = followPicks;
  const followsStarted = useRef(false);
  useEffect(() => {
    const picks = readPendingFollows();
    if (!signedIn || !picks.length || followsStarted.current) return;
    followsStarted.current = true;
    saveFollows(picks);
  }, [signedIn, saveFollows]);

  const topicFollows = useFollowTopics();
  const { mutate: followTopics } = topicFollows;
  const topicFollowsStarted = useRef(false);
  useEffect(() => {
    const ids = readPendingTopicFollows();
    if (!signedIn || !ids.length || topicFollowsStarted.current) return;
    topicFollowsStarted.current = true;
    followTopics(ids);
  }, [signedIn, followTopics]);

  // A guest who followed a pick before signing in arrives filtered to it while the follow is still saving.
  const saving = topics.isFetching || follows.isFetching
    || (readPendingFollows().length > 0 && !followPicks.isError)
    || (readPendingTopicFollows().length > 0 && !topicFollows.isError);

  return { topic, followPicks, topicFollows, saving };
}

export type PendingPicks = ReturnType<typeof useSavePendingPicks>;
