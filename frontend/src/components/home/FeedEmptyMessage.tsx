import React from "react";
import { Link } from "react-router-dom";

interface Props {
  following: boolean;
  topicOnly: boolean;
  filtering: boolean;
  /** Set when the one selected bubble is a topic, so the message can offer to edit it. */
  onEditTopic?: () => void;
}

/** What the home feed says when no papers match its tab, bubbles and date range. */
export const FeedEmptyMessage: React.FC<Props> = ({ following, topicOnly, filtering, onEditTopic }) => {
  if (onEditTopic) {
    return <>No papers about this topic match these filters. Widen the date range or <button type="button" className="link-button" onClick={onEditTopic}>edit the topic</button>.</>;
  }
  if (filtering) return <>No papers match the selected bubbles in this window. Widen the date range or pick more bubbles.</>;
  if (topicOnly) return <>No papers about your topics match these filters. Widen the date range or follow more topics.</>;
  if (following) {
    return <>No papers from your topics or follows match these filters. Widen the date range, or follow more from <Link to="/tasks">tasks</Link>, <Link to="/methods">methods</Link>, benchmark, author, or organization pages.</>;
  }
  return <>No papers in this window.</>;
};
