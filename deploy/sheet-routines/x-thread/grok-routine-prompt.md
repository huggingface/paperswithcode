Routine: find X threads for Papers with Code
Schedule: 4 times a day, at 02:30, 08:30, 14:30 and 20:30 UTC (each run lands 30 minutes before the PwC import picks the sheet up)

1. Open https://paperswithcode.co/api/v1/x-threads/wanted?days=30&limit=100&offset=0
   It is JSON: recent trending papers that still have no X thread on Papers with Code,
   most trending first. Each paper has paper_id, arxiv_id, title, short_name, authors,
   organizations, project_pages, repositories and citation_count.
   Work through every page: when the response has a "next_offset" number, open the same
   URL with offset=<next_offset>; stop when next_offset is null (about 6 pages).

2. Go through the papers in the order the JSON lists them, starting at the top: the first
   papers are the most trending and matter most. Skip a paper that has a row in the
   "Grok searched" tab from the last 12 hours (see step 5). For each other paper, search X
   for posts that introduce, announce or explain that paper.
   Search with, in this order:
   - the arXiv ID (e.g. "2611.32203"), arxiv.org/abs/<id> and huggingface.co/papers/<id>
   - the project page URL and the GitHub repository URL
   - the short_name (e.g. "OmniEVIE"), then the title
   Prefer, in this order: a post by one of the paper's authors, a post by the lab or
   company account of one of its organizations, and a post by a well-known paper curator
   (for example @_akhaliq, @omarsar0 or @arankomatsuzaki) that describes this paper's content.
   Take the first post of a thread, not a reply. At most 2 posts per paper.

3. Skip these: posts that only say "thanks for sharing" or "congrats", bare links without
   a description, lists of many accepted papers, trending or upvote promotions, posts about
   a different paper, and anything you are not sure about. Leaving a paper out is better
   than a wrong match. Only write a post you have actually opened on X. Never write a
   URL you have not seen.

4. Append one row per post to the tab "Grok hourly" in the Google Sheet "PwC X threads"
   (create that tab with the header row below if it does not exist; never write to the
   "New …" tabs or "All threads", which belong to the daily adder). Columns:
   paper_id, arxiv_id, title, paper_url, post_url, poster_handle, confidence, match_reason, source
   - paper_url = the paper's "url" from the JSON
   - post_url = https://x.com/<handle>/status/<id>
   - confidence = high / medium
   - match_reason = one short line (e.g. "first author announces the paper with a demo video")
   - source = grok-bot
   Do not edit or delete existing rows. Skip a post_url that is already in the sheet.

5. For every paper you searched and found no post for, append one row to the tab
   "Grok searched" in the same sheet (create it with this header if missing):
   paper_id, arxiv_id, title, searched_at, note
   - searched_at = the current UTC time as YYYY-MM-DD HH:MM
   - note = one short line, e.g. "no author or lab post yet" or "only thanks-for-sharing replies"
   Never put these rows in "Grok hourly". Search such papers again after 12 hours, since
   authors often post days after the arXiv release.

6. Write paper_id as plain digits (131856, not 131856.0).


--- Addition for the "X thread daily adder" (older backlog, most-cited first) ---

For the older backlog, instead of going through papers by date, work through
https://paperswithcode.co/api/v1/x-threads/wanted?sort=citations&days=3650&limit=100&offset=0
which lists papers with no X thread, most cited first (citation_count is in each entry).
Page with offset=<next_offset>. Remember the offset you stopped at and continue from there
on the next run, going back to offset=0 about once a week (papers you linked drop off the
list, so it shifts). Search and write rows exactly as you do today.
