import { TrendingPreview } from "@/components/home/TrendingPreview";
import { trendingFeed } from "@/lib/api/trendingFeed";
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { BrowserRouter, MemoryRouter, Routes, Route, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { researchApi, TOPIC_LIMIT } from '@/lib/api/research';
import { ApiError } from '@/lib/apiTransport';
import { catalogApi } from '@/lib/api/catalog';
import { papersApi } from '@/lib/api/papers';
import FollowingView from './FollowingView';
import FeedView from './FeedView';

const auth = vi.hoisted(() => ({ user: { hf_subject: 'alice', username: 'alice' } as { hf_subject: string; username: string } | null, isLoading: false }));
vi.mock('@/lib/authContext', () => ({ useAuth: () => auth, useOptionalAuth: () => auth }));
const login = vi.hoisted(() => ({ hfLoginUrl: vi.fn(() => window.location.href) }));
vi.mock('@/lib/apiUrl', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/apiUrl')>(), hfLoginUrl: login.hfLoginUrl,
}));
vi.mock('@/hooks/useIntersectionObserver', () => ({ useIntersectionObserver: () => ({ targetRef: () => {}, isIntersecting: false }) }));
const paper = { id: '1', arxiv_id: '2610.12345', title: 'A paper', abstract: 'Full abstract.',
  published: '2026-10-10', authors: ['An Author'], version: '1', is_latest_version: true,
  citation_count: 12, url_abs: null, url_pdf: null, thumbnail_url: '/api/thumbnails/example.png' };
function renderFeed(path = '/following') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/" element={<FeedView />} /><Route path="/following" element={<FollowingView />} />
  </Routes></MemoryRouter></QueryClientProvider>);
}
beforeEach(() => {
  auth.user = { hf_subject: 'alice', username: 'alice' };
  vi.stubEnv('VITE_CHAT_ENABLED', '0');
  vi.spyOn(catalogApi, 'topTasks').mockResolvedValue([]);
  vi.spyOn(catalogApi, 'trendingTasks').mockResolvedValue({ results: [], recent_days: 7, baseline_days: 30 });
  vi.spyOn(researchApi, 'followSuggestions').mockResolvedValue({ authors: [
    { entity_id: 266, name: 'Yann LeCun', url: '/authors/266', image_url: '/api/v1/authors/266/photo/abc.jpg' },
    { entity_id: 25, name: 'Yoshua Bengio', url: '/authors/25', image_url: null },
    { entity_id: 264, name: 'Kaiming He', url: '/authors/264', image_url: null },
  ], organizations: [] });
  vi.spyOn(catalogApi, 'trendingMethods').mockResolvedValue({ results: [], recent_days: 7, baseline_days: 30 } as never);
  vi.spyOn(papersApi, 'list').mockResolvedValue({ count: 0, results: [], next_page: null, previous_page: null });
  vi.spyOn(researchApi, 'follows').mockResolvedValue([
    { kind: 'task', entity_id: 1, name: 'Task', url: '/tasks/task', created_at: '' },
  ]);
  vi.spyOn(researchApi, 'following').mockResolvedValue([{ paper, paper_key: 'arxiv:2610.12345',
    title: paper.title, url: '/paper/2610.12345', summary: 'Short summary.', published: paper.published,
    reasons: ['Task'], scores: [] }]);
  vi.spyOn(researchApi, 'topics').mockResolvedValue([]);
  vi.spyOn(researchApi, 'featuredTopics').mockResolvedValue([]);
  vi.spyOn(researchApi, 'popularFollows').mockResolvedValue([]);
  vi.spyOn(researchApi, 'topicMatches').mockResolvedValue([]);
  vi.spyOn(researchApi, 'followingNewCount').mockResolvedValue({ count: 0 });
});
const REWORD = 'Reword Real-time video generation';
// The feed pop-up keeps your topics on its first tab and catalog follows on the second.
const CATALOG_TAB = /Tasks, methods/;
const TOPICS_TAB = /^Topics/;
async function showTab(name: RegExp) {
  fireEvent.mouseDown(await screen.findByRole('tab', { name }));
}
const topic = { id: 1, text: 'real-time video generation', label: null, set_at: '2026-10-28T10:00:00Z', status: 'done' as const,
  judged: 10, total: 10, suggestions: [], is_public: true, is_creator: true };
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllEnvs(); sessionStorage.clear(); localStorage.clear(); login.hfLoginUrl.mockClear(); });
it('renders following in the existing tab row with standard paper cards and thumbnails', async () => {
  const { container } = renderFeed();
  await screen.findByText('A paper');
  expect(container.querySelector('.paper-card .paper-thumb-wrap img')).toHaveAttribute('src', expect.stringContaining('/api/thumbnails/example.png'));
  expect(container.querySelector('.paper-authors')).toHaveTextContent('An Author');
  expect(container.querySelector('.paper-follow-reason')).toHaveTextContent('Because you follow Task');
  expect(screen.getByText('Full abstract.')).toBeInTheDocument();
  const tab = screen.getByRole('button', { name: 'following' });
  expect(tab).toHaveClass('active');
  expect(tab.parentElement?.textContent).toBe('trendingfollowing');
  expect(screen.queryByText('Discover')).not.toBeInTheDocument();
  expect(papersApi.list).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'trending' }));
  expect(await screen.findByText('No papers in this window.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'trending' })).toHaveClass('active');
  expect(papersApi.list).toHaveBeenLastCalledWith(expect.objectContaining({ order_by: 'trending' }));
});
it('opens Following from the public feed', async () => {
  renderFeed('/');
  await screen.findByText('No papers in this window.');
  expect(researchApi.following).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'following' }));
  await screen.findByText('A paper');
  expect(screen.getByRole('button', { name: 'following' })).toHaveClass('active');
});
it('names every distinct follow that matched, collapsing subtasks and long lists', async () => {
  vi.mocked(researchApi.following).mockResolvedValue([{ paper, paper_key: 'arxiv:2610.12345',
    title: paper.title, url: '/paper/2610.12345', summary: '', published: paper.published,
    reasons: ['Agents (subtask)', 'Agents', 'Reasoning', 'Jane Doe', 'Hugging Face'], scores: [] }]);
  const { container } = renderFeed();
  await screen.findByText('A paper');
  expect(container.querySelector('.paper-follow-reason')).toHaveTextContent('Because you follow Agents, Reasoning and 2 more');
});
it('asks signed-out visitors for a topic and picks, and signs them in when they submit', async () => {
  auth.user = null;
  vi.mocked(catalogApi.trendingTasks).mockResolvedValue({ results: [
    { id: '7', name: 'Object Detection', slug: 'object-detection', share_lift: 2 } as never,
  ], recent_days: 7, baseline_days: 30 });
  renderFeed();
  expect(await screen.findByRole('dialog', { name: 'Build your research feed' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Build your personal research feed', hidden: true })).toBeInTheDocument();
  expect(screen.queryByText(/Sign in/)).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: /Browse tasks/ })).not.toBeInTheDocument();
  const input = screen.getByRole('textbox', { name: 'Research topic' });
  fireEvent.change(input, { target: { value: '  speculative   decoding ' } });
  await showTab(CATALOG_TAB);
  fireEvent.click(await screen.findByRole('button', { name: 'Object Detection' }));
  expect(screen.getByRole('tab', { name: CATALOG_TAB })).toHaveTextContent('1');
  await showTab(TOPICS_TAB);
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Research topic' }), { key: 'Enter' });
  expect(login.hfLoginUrl).toHaveBeenCalledWith('/following');
  expect(sessionStorage.getItem('pwc:following-pending-topic')).toBe('speculative decoding');
  expect(JSON.parse(sessionStorage.getItem('pwc:following-pending-follows') ?? '[]'))
    .toEqual([{ kind: 'task', id: '7', name: 'Object Detection', follow: true }]);
  expect(researchApi.following).not.toHaveBeenCalled();
});

it('saves the topic a visitor submitted before signing in', async () => {
  sessionStorage.setItem('pwc:following-pending-topic', 'speculative decoding');
  vi.spyOn(researchApi, 'addTopic').mockResolvedValue({ ...topic, text: 'speculative decoding', status: 'pending' });
  renderFeed();
  await waitFor(() => expect(researchApi.addTopic).toHaveBeenCalledTimes(1));
  expect(researchApi.addTopic).toHaveBeenCalledWith('speculative decoding');
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-topic')).toBeNull());
});

it('follows the tasks and methods a visitor picked before signing in', async () => {
  sessionStorage.setItem('pwc:following-pending-follows', JSON.stringify([{ kind: 'task', id: '7', name: 'Object Detection' }]));
  vi.spyOn(researchApi, 'setFollow').mockRejectedValueOnce(new Error('down')).mockResolvedValueOnce(undefined);
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  expect(screen.getByText(/Could not follow Object Detection/)).toBeInTheDocument();
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-follows')).toBeNull());
  expect(researchApi.setFollow).toHaveBeenCalledTimes(2);
  expect(researchApi.setFollow).toHaveBeenLastCalledWith('task', '7', true);
});

it('keeps the pop-up closed while saving picks a guest made before signing in', async () => {
  sessionStorage.setItem('pwc:following-pending-follows', JSON.stringify([{ kind: 'author', id: '266', name: 'Yann LeCun' }]));
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.following).mockResolvedValue([]);
  vi.spyOn(researchApi, 'setFollow').mockResolvedValue(undefined);
  renderFeed();
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-follows')).toBeNull());
  expect(await screen.findByRole('button', { name: 'Build your feed' })).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});

it('saves the topic even when a picked follow fails, and reports the failure', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.following).mockResolvedValue([]);
  vi.spyOn(researchApi, 'setFollow').mockRejectedValue(new Error('down'));
  vi.spyOn(researchApi, 'addTopic').mockResolvedValue({ ...topic, status: 'pending' });
  renderFeed();
  await showTab(CATALOG_TAB);
  fireEvent.click(await screen.findByRole('button', { name: 'Yann LeCun' }));
  await showTab(TOPICS_TAB);
  fireEvent.change(screen.getByRole('textbox', { name: 'Research topic' }), { target: { value: 'real-time video generation' } });
  fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
  await waitFor(() => expect(researchApi.addTopic).toHaveBeenCalledWith('real-time video generation'));
  expect(await screen.findByText('Could not save your feed. Please try again.')).toBeInTheDocument();
  expect(screen.getByRole('dialog')).toBeInTheDocument();
});

it('retries a topic whose backfill failed from the pop-up', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([{ ...topic, status: 'failed' }]);
  vi.spyOn(researchApi, 'updateTopic').mockResolvedValue({ ...topic, status: 'pending' });
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  fireEvent.click(await screen.findByRole('button', { name: REWORD }));
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(researchApi.updateTopic).toHaveBeenCalledWith(1, 'real-time video generation'));
});
it('keeps a pre-sign-in topic and offers a retry when saving it fails', async () => {
  sessionStorage.setItem('pwc:following-pending-topic', 'speculative decoding');
  vi.spyOn(researchApi, 'addTopic').mockRejectedValueOnce(new Error('down'))
    .mockResolvedValueOnce({ ...topic, text: 'speculative decoding', status: 'pending' });
  renderFeed();
  expect(await screen.findByText(/Could not follow “speculative decoding”/)).toBeInTheDocument();
  expect(sessionStorage.getItem('pwc:following-pending-topic')).toBe('speculative decoding');
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-topic')).toBeNull());
  expect(researchApi.addTopic).toHaveBeenCalledTimes(2);
});

it('explains and drops a pre-sign-in topic the server refuses', async () => {
  sessionStorage.setItem('pwc:following-pending-topic', 'harness engineering');
  const body = JSON.stringify({ detail: '“harness engineering” is already a task; follow Harness Engineering instead' });
  vi.spyOn(researchApi, 'addTopic').mockRejectedValueOnce(new ApiError(new Response(body, { status: 409 }), body));
  renderFeed();
  expect(await screen.findByText(/follow Harness Engineering instead\./)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  expect(sessionStorage.getItem('pwc:following-pending-topic')).toBeNull();
});

it('drops a stashed guest topic once another topic is saved', async () => {
  sessionStorage.setItem('pwc:following-pending-topic', 'old guest topic');
  vi.spyOn(researchApi, 'addTopic').mockRejectedValueOnce(new Error('down'))
    .mockResolvedValueOnce({ ...topic, status: 'pending' });
  renderFeed();
  expect(await screen.findByText(/Could not follow “old guest topic”/)).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Edit feed' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Research topic' }), { target: { value: 'real-time video generation' } });
  fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-topic')).toBeNull());
});

it('explains how to follow when a signed-in account follows nothing yet', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.following).mockResolvedValue([]);
  vi.mocked(catalogApi.trendingTasks).mockResolvedValue({ results: [
    { id: '7', name: 'Object Detection', slug: 'object-detection', share_lift: 2 } as never,
  ], recent_days: 7, baseline_days: 30 });
  vi.mocked(catalogApi.trendingMethods).mockResolvedValue({ results: [
    { id: '9', name: 'LoRA', slug: 'lora' },
  ], recent_days: 7, baseline_days: 30 } as never);
  vi.mocked(researchApi.followSuggestions).mockResolvedValue({ authors: [
    { entity_id: 266, name: 'Yann LeCun', url: '/authors/266', image_url: '/api/v1/authors/266/photo/abc.jpg' },
  ], organizations: [
    { entity_id: 1, name: 'Microsoft', url: '/orgs/microsoft', image_url: null },
    { entity_id: 3, name: 'NVIDIA', url: '/orgs/nvidia', image_url: '/api/v1/organizations/nvidia/logo/abc.png' },
  ] });
  vi.spyOn(researchApi, 'addTopic').mockResolvedValue({ ...topic, status: 'pending' });
  vi.spyOn(researchApi, 'setFollow').mockResolvedValue(undefined);
  renderFeed();
  expect(await screen.findByRole('dialog', { name: 'Build your research feed' })).toBeInTheDocument();
  expect(screen.queryByText(/match these filters/)).not.toBeInTheDocument();
  expect(screen.getAllByRole('textbox', { name: 'Research topic' })).toHaveLength(1);
  expect(screen.getByRole('tab', { name: TOPICS_TAB })).toHaveAttribute('aria-selected', 'true');
  await showTab(CATALOG_TAB);
  const task = await screen.findByRole('button', { name: 'Object Detection' });
  expect(task).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(task);
  expect(task).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(await screen.findByRole('button', { name: 'LoRA' }));
  fireEvent.click(screen.getByRole('button', { name: 'Yann LeCun' }));
  const nvidia = await screen.findByRole('button', { name: 'NVIDIA' });
  expect(nvidia.querySelector('img')).toHaveAttribute('src', '/api/v1/organizations/nvidia/logo/abc.png');
  fireEvent.click(nvidia);
  await showTab(TOPICS_TAB);
  fireEvent.change(screen.getByRole('textbox', { name: 'Research topic' }), { target: { value: 'real-time video generation' } });
  fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
  await waitFor(() => expect(researchApi.addTopic).toHaveBeenCalledWith('real-time video generation'));
  expect(researchApi.setFollow).toHaveBeenCalledWith('task', '7', true);
  expect(researchApi.setFollow).toHaveBeenCalledWith('method', '9', true);
  expect(researchApi.setFollow).toHaveBeenCalledWith('author', '266', true);
  expect(researchApi.setFollow).toHaveBeenCalledWith('organization', '3', true);
});

it('fills two rows per group with suggestions, then links to browse the rest', async () => {
  // jsdom has no layout: lay chips out four per row.
  vi.spyOn(HTMLElement.prototype, 'offsetTop', 'get').mockImplementation(function (this: HTMLElement) {
    const visible = [...(this.parentElement?.children ?? [])].filter(element => !(element as HTMLElement).hidden);
    return Math.floor(visible.indexOf(this) / 4) * 30;
  });
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.following).mockResolvedValue([]);
  vi.mocked(catalogApi.trendingTasks).mockResolvedValue({ results: Array.from({ length: 8 }, (_, i) => (
    { id: String(i + 1), name: `Task ${i + 1}`, slug: `task-${i + 1}`, share_lift: 2 } as never)), recent_days: 7, baseline_days: 30 });
  renderFeed();
  await showTab(CATALOG_TAB);
  // Eight tasks and the browse link need three rows, so the last task gives way.
  expect(await screen.findByRole('button', { name: 'Task 7' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Task 8' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Yann LeCun' }).querySelector('img'))
    .toHaveAttribute('src', '/api/v1/authors/266/photo/abc.jpg');
  // Authors without a photo show their initials.
  expect(screen.getByRole('button', { name: 'Kaiming He' })).toHaveTextContent('KH');
  expect(screen.queryByRole('button', { name: 'Fei-Fei Li' })).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Browse tasks' })).toHaveAttribute('href', '/tasks');
});

it('shows what the account already follows first, and unfollows on save', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([
    { kind: 'task', entity_id: 895, name: 'Long-Horizon Agents', url: '/tasks/long-horizon-agents', created_at: '' },
    { kind: 'benchmark', entity_id: 12, name: 'SWE-bench Verified', url: '/benchmark/swe-bench-verified', created_at: '' },
  ]);
  vi.mocked(catalogApi.trendingTasks).mockResolvedValue({ results: [
    { id: '895', name: 'Long-Horizon Agents', slug: 'long-horizon-agents', share_lift: 2 } as never,
    { id: '7', name: 'Object Detection', slug: 'object-detection', share_lift: 2 } as never,
  ], recent_days: 7, baseline_days: 30 });
  vi.spyOn(researchApi, 'setFollow').mockResolvedValue(undefined);
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  expect(await screen.findByRole('dialog', { name: 'Edit your research feed' })).toBeInTheDocument();
  await showTab(CATALOG_TAB);
  const followed = await screen.findByRole('button', { name: 'Long-Horizon Agents' });
  expect(followed).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getAllByRole('button', { name: 'Long-Horizon Agents' })).toHaveLength(1);
  expect(screen.getByRole('button', { name: 'Object Detection' })).toHaveAttribute('aria-pressed', 'false');
  expect(screen.getByRole('button', { name: 'SWE-bench Verified' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('link', { name: 'Browse benchmarks' })).toHaveAttribute('href', '/tasks');
  fireEvent.click(followed);
  expect(followed).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(researchApi.setFollow).toHaveBeenCalledWith('task', '895', false));
});

it('keeps a chip selected when its follow saved but the topic did not', async () => {
  vi.mocked(catalogApi.trendingTasks).mockResolvedValue({ results: [
    { id: '7', name: 'Object Detection', slug: 'object-detection', share_lift: 2 } as never,
  ], recent_days: 7, baseline_days: 30 });
  vi.spyOn(researchApi, 'setFollow').mockImplementation(async () => {
    vi.mocked(researchApi.follows).mockResolvedValue([
      { kind: 'task', entity_id: 1, name: 'Task', url: '/tasks/task', created_at: '' },
      { kind: 'task', entity_id: 7, name: 'Object Detection', url: '/tasks/object-detection', created_at: '' },
    ]);
  });
  vi.spyOn(researchApi, 'addTopic').mockRejectedValue(new Error('down'));
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  await showTab(CATALOG_TAB);
  fireEvent.click(await screen.findByRole('button', { name: 'Object Detection' }));
  await showTab(TOPICS_TAB);
  fireEvent.change(screen.getByRole('textbox', { name: 'Research topic' }), { target: { value: 'real-time video generation' } });
  fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
  expect(await screen.findByText('Could not save your feed. Please try again.')).toBeInTheDocument();
  await waitFor(() => expect(vi.mocked(researchApi.follows).mock.calls.length).toBeGreaterThanOrEqual(2));
  await showTab(CATALOG_TAB);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Object Detection' })).toHaveAttribute('aria-pressed', 'true'));
  fireEvent.click(screen.getByRole('button', { name: 'Follow' }));
  await waitFor(() => expect(researchApi.addTopic).toHaveBeenCalledTimes(2));
  expect(researchApi.setFollow).toHaveBeenCalledTimes(1);
});

it('keeps the filter hint when follows exist but nothing matches', async () => {
  vi.mocked(researchApi.following).mockResolvedValue([]);
  renderFeed();
  expect(await screen.findByText(/No papers from your topics or follows match these filters/)).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Build your personal research feed' })).not.toBeInTheDocument();
});

it('offers a retry instead of claiming the feed is empty when loading fails', async () => {
  vi.mocked(researchApi.following).mockRejectedValueOnce(new Error('Unavailable'));
  renderFeed();
  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to load papers.');
  expect(screen.queryByText(/No papers from your follows/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await screen.findByText('A paper');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('sends the date filter to Following without resource filters', async () => {
  renderFeed();
  await screen.findByText('A paper');
  // Following defaults to its 30-day window.
  expect(screen.getByRole('button', { name: 'Last Month' })).toHaveClass('active');
  const [, defaults] = vi.mocked(researchApi.following).mock.calls[0];
  expect(defaults?.startDate).toBeDefined();
  expect(screen.queryByRole('button', { name: /Has code/ })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Has artifacts/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'All Time' }));
  await vi.waitFor(() => expect(researchApi.following).toHaveBeenLastCalledWith(0, {
    startDate: undefined, endDate: undefined, topicOnly: false, topicIds: [], follows: [],
  }));
});

it('keeps the date range when switching from the public feed to Following', async () => {
  renderFeed('/?start_date=2026-09-01&end_date=2026-09-30&order_by=date_published');
  await screen.findByText('No papers in this window.');
  fireEvent.click(screen.getByRole('button', { name: 'following' }));
  await screen.findByText('A paper');
  expect(researchApi.following).toHaveBeenLastCalledWith(0, {
    startDate: '2026-09-01', endDate: '2026-09-30', topicOnly: false, topicIds: [], follows: [],
  });
});

it('shows topics, then follows grouped by kind, as filter bubbles with the homepage sidebar', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([topic]);
  vi.mocked(researchApi.follows).mockResolvedValue([
    { kind: 'method', entity_id: 4, name: 'LoRA', url: '/methods/lora', created_at: '2026-10-02' },
    { kind: 'task', entity_id: 1, name: 'Coding Agents', url: '/tasks/coding-agents', created_at: '2026-10-01' },
    { kind: 'task', entity_id: 2, name: 'Video Inpainting', url: '/tasks/video-inpainting', created_at: '2026-10-03',
      parent_slug: 'image-inpainting' },
    { kind: 'organization', entity_id: 7, name: 'Liquid AI', url: '/orgs/liquid-ai', created_at: '2026-09-01',
      image_url: '/logo.png' },
  ]);
  const { container } = renderFeed();
  const row = await screen.findByRole('navigation', { name: 'Filter your feed' });
  await within(row).findByRole('link', { name: 'Liquid AI' });
  expect([...row.children].map(bubble => bubble.textContent)).toEqual([
    'All', 'Real-time video generation', 'Liquid AI', 'Video Inpainting', 'Coding Agents', 'LoRA', 'Edit feed',
  ]);
  expect(within(row).getByRole('link', { name: 'All' })).toHaveAttribute('aria-current', 'true');
  expect(within(row).getByRole('link', { name: 'Liquid AI' })).toHaveAttribute('href', '/following?follow=organization%3A7');
  expect(within(row).getByRole('link', { name: 'Liquid AI' }).querySelector('img')).toHaveAttribute('src', '/logo.png');
  // Tasks borrow the /tasks icons; methods and topics are text only.
  expect(within(row).getByRole('link', { name: 'Coding Agents' }).querySelector('svg')).not.toBeNull();
  expect(within(row).getByRole('link', { name: 'LoRA' }).querySelector('svg, img')).toBeNull();
  expect(within(row).getByRole('link', { name: 'Real-time video generation' }).querySelector('svg, img')).toBeNull();
  expect(within(row).getByRole('link', { name: 'Real-time video generation' })).toHaveAttribute('href', '/following?topic=1');
  expect(screen.queryByText('You follow')).not.toBeInTheDocument();
  expect(container.querySelector('.sidebar-section-top-domains')).not.toBeNull();
});
it('collapses a long row behind +N more, keeping selected bubbles visible', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue(Array.from({ length: 15 }, (_, i) => (
    { kind: 'task' as const, entity_id: i + 1, name: `Task ${i + 1}`, url: `/tasks/task-${i + 1}`, created_at: `2026-10-${String(30 - i).padStart(2, '0')}` })));
  renderFeed('/following?follow=task:15');
  const row = await screen.findByRole('navigation', { name: 'Filter your feed' });
  expect(await within(row).findByRole('link', { name: 'Task 15' })).toHaveAttribute('aria-current', 'true');
  expect(within(row).queryByRole('link', { name: 'Task 13' })).not.toBeInTheDocument();
  fireEvent.click(within(row).getByRole('button', { name: '+2 more' }));
  expect(within(row).getByRole('link', { name: 'Task 13' })).toBeInTheDocument();
});
it('hides +N more when every bubble past the fold is selected', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue(Array.from({ length: 15 }, (_, i) => (
    { kind: 'task' as const, entity_id: i + 1, name: `Task ${i + 1}`, url: `/tasks/task-${i + 1}`, created_at: `2026-10-${String(30 - i).padStart(2, '0')}` })));
  renderFeed('/following?follow=task:13&follow=task:14&follow=task:15');
  const row = await screen.findByRole('navigation', { name: 'Filter your feed' });
  expect(await within(row).findByRole('link', { name: 'Task 13' })).toHaveAttribute('aria-current', 'true');
  expect(within(row).queryByRole('button', { name: /more/ })).not.toBeInTheDocument();
});
it('filters the feed to one follow from its bubble', async () => {
  renderFeed('/following?follow=task:1');
  await waitFor(() => expect(researchApi.following).toHaveBeenCalledWith(0, expect.objectContaining({ follows: ['task:1'], topicIds: [] })));
  const bubble = await screen.findByRole('link', { name: 'Task' });
  expect(bubble).toHaveAttribute('aria-current', 'true');
  expect(bubble).toHaveAttribute('href', '/following');
});
it('selects several bubbles at once and shows papers matching any of them', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([topic, { ...topic, id: 2, text: 'speculative decoding' }]);
  renderFeed('/following?topic=1');
  const row = await screen.findByRole('navigation', { name: 'Filter your feed' });
  // Unselected bubbles add themselves to the selection; selected ones remove themselves.
  expect(await within(row).findByRole('link', { name: 'Speculative decoding' })).toHaveAttribute('href', '/following?topic=1&topic=2');
  expect(await within(row).findByRole('link', { name: 'Task' })).toHaveAttribute('href', '/following?topic=1&follow=task%3A1');
  fireEvent.click(within(row).getByRole('link', { name: 'Task' }));
  await waitFor(() => expect(researchApi.following).toHaveBeenLastCalledWith(0, expect.objectContaining({ topicIds: [1], follows: ['task:1'] })));
  expect(within(row).getByRole('link', { name: 'Task' })).toHaveAttribute('aria-current', 'true');
  expect(within(row).getByRole('link', { name: 'Real-time video generation' })).toHaveAttribute('aria-current', 'true');
  expect(within(row).getByRole('link', { name: 'Real-time video generation' })).toHaveAttribute('href', '/following?follow=task%3A1');
  expect(within(row).getByRole('link', { name: 'All' })).not.toHaveAttribute('aria-current');
  fireEvent.click(within(row).getByRole('link', { name: 'All' }));
  await waitFor(() => expect(researchApi.following).toHaveBeenLastCalledWith(0, expect.objectContaining({ topicIds: [], follows: [] })));
});
it('drops a filter whose follow is gone, keeping the rest of the selection', async () => {
  renderFeed('/following?follow=task:99');
  await waitFor(() => expect(researchApi.following).toHaveBeenLastCalledWith(0, expect.objectContaining({ follows: [] })));
  expect(await screen.findByRole('link', { name: 'All' })).toHaveAttribute('aria-current', 'true');
  cleanup();
  renderFeed('/following?follow=task:99&follow=task:1');
  await waitFor(() => expect(researchApi.following).toHaveBeenLastCalledWith(0, expect.objectContaining({ follows: ['task:1'] })));
});
it('opens the feed pop-up from ?edit=1, as Settings links it', async () => {
  renderFeed('/following?edit=1');
  expect(await screen.findByRole('dialog', { name: 'Edit your research feed' })).toBeInTheDocument();
});
it('rewords a topic from the pop-up and closes it after saving', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([topic]);
  vi.spyOn(researchApi, 'updateTopic').mockResolvedValue({ ...topic, text: 'video world models' });
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  fireEvent.click(await screen.findByRole('button', { name: REWORD }));
  const input = await screen.findByRole('textbox', { name: 'Research topic' });
  expect(input).toHaveValue('real-time video generation');
  fireEvent.change(input, { target: { value: 'video world models' } });
  fireEvent.click(screen.getByRole('button', { name: 'Update topic' }));
  await waitFor(() => expect(researchApi.updateTopic).toHaveBeenCalledWith(1, 'video world models'));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});
it('adds another topic from Edit feed and can drop an existing one in the same save', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([topic, { ...topic, id: 2, text: 'speculative decoding' }]);
  vi.spyOn(researchApi, 'addTopic').mockResolvedValue({ ...topic, id: 3, text: 'robot learning' });
  vi.spyOn(researchApi, 'removeTopic').mockResolvedValue(undefined);
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  const input = await screen.findByRole('textbox', { name: 'Research topic' });
  expect(input).toHaveValue('');
  const other = screen.getByRole('button', { name: 'Speculative decoding' });
  expect(other).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(other);
  fireEvent.change(input, { target: { value: 'robot learning' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(researchApi.addTopic).toHaveBeenCalledWith('robot learning'));
  expect(researchApi.removeTopic).toHaveBeenCalledWith(2);
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
});
it('removes a topic from its trash button on save, and can undo before saving', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([topic, { ...topic, id: 2, text: 'speculative decoding' }]);
  vi.spyOn(researchApi, 'removeTopic').mockResolvedValue(undefined);
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Remove Real-time video generation' }));
  expect(screen.getByRole('button', { name: 'Real-time video generation' })).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(screen.getByRole('button', { name: 'Keep Real-time video generation' }));
  expect(screen.getByRole('button', { name: 'Real-time video generation' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: 'Remove Speculative decoding' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(researchApi.removeTopic).toHaveBeenCalledWith(2));
  expect(researchApi.removeTopic).not.toHaveBeenCalledWith(1);
});
it('keeps Edit feed at the topic limit and explains it', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue(Array.from({ length: TOPIC_LIMIT }, (_, i) => ({ ...topic, id: i + 1, text: `topic ${i}` })));
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  expect(await screen.findByText(/You follow 10 topics, the most allowed/)).toBeInTheDocument();
});
it('filters the feed to one topic from its bubble and back', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([topic, { ...topic, id: 2, text: 'speculative decoding' }]);
  renderFeed('/following?topic=1');
  await waitFor(() => expect(researchApi.following).toHaveBeenCalledWith(0, expect.objectContaining({ topicIds: [1], topicOnly: false })));
  const bubble = await screen.findByRole('link', { name: 'Real-time video generation' });
  expect(bubble).toHaveAttribute('aria-current', 'true');
  expect(bubble).toHaveAttribute('href', '/following');
  expect(screen.getByRole('link', { name: 'Speculative decoding' })).toHaveAttribute('href', '/following?topic=1&topic=2');
  expect(screen.queryByText(/Showing only papers about/)).not.toBeInTheDocument();
});
it('still filters to every topic for older only=topic links', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([topic]);
  renderFeed('/following?only=topic');
  await waitFor(() => expect(researchApi.following).toHaveBeenCalledWith(0, expect.objectContaining({ topicOnly: true })));
  expect(await screen.findByText(/Showing only papers about your topics/)).toBeInTheDocument();
});
it('offers accounts without a topic the pop-up from Edit feed above their follows feed', async () => {
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  expect(await screen.findByRole('textbox', { name: 'Research topic' })).toBeInTheDocument();
  expect(await screen.findByText('A paper')).toBeInTheDocument();
});
it('leaves the topic pop-up closed after the only topic is removed', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.topics).mockResolvedValue([topic]);
  vi.spyOn(researchApi, 'removeTopic').mockImplementation(async () => {
    vi.mocked(researchApi.topics).mockResolvedValue([]);
  });
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Real-time video generation' }));
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  expect(await screen.findByRole('heading', { name: 'Build your personal research feed', hidden: true })).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(screen.getByRole('button', { name: 'Build your feed' })).toBeInTheDocument();
});
it('shows the feed for an account that follows only a topic', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.topics).mockResolvedValue([{ ...topic, status: 'running', judged: 200, total: 4700 }]);
  renderFeed();
  expect(await screen.findByText(/Showing the closest papers about \u201cReal-time video generation\u201d now/)).toBeInTheDocument();
  expect(await screen.findByText('A paper')).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Build your personal research feed' })).not.toBeInTheDocument();
});
it('names only the building topics the selected bubbles show', async () => {
  vi.mocked(researchApi.topics).mockResolvedValue([
    { ...topic, status: 'running', judged: 200, total: 4700 },
    { ...topic, id: 2, text: 'speculative decoding', status: 'done' },
  ]);
  renderFeed('/following?topic=2');
  expect(await screen.findByText('A paper')).toBeInTheDocument();
  expect(screen.queryByText(/Showing the closest papers/)).not.toBeInTheDocument();
  cleanup();
  renderFeed('/following?follow=task:1');
  expect(await screen.findByText('A paper')).toBeInTheDocument();
  expect(screen.queryByText(/Showing the closest papers/)).not.toBeInTheDocument();
  cleanup();
  renderFeed('/following?topic=1&topic=2');
  expect(await screen.findByText(/Showing the closest papers about \u201cReal-time video generation\u201d now/)).toBeInTheDocument();
});
it('has no separate trending (X) tab: X likes are part of the trending score', async () => {
  renderFeed('/');
  expect(await screen.findByRole('button', { name: 'trending' })).toHaveClass('active');
  expect(screen.queryByRole('button', { name: 'trending (X)' })).not.toBeInTheDocument();
});

it('keeps popular topics out of the bubble row and offers them in Edit feed', async () => {
  vi.mocked(researchApi.featuredTopics).mockResolvedValue([{ id: 23, text: 'OCR releases', label: null, followers: 5,
    creator: { username: 'nielsr', avatar_url: 'https://huggingface.co/api/users/nielsr/avatar?redirect=true' } }]);
  renderFeed();
  const row = await screen.findByRole('navigation', { name: 'Filter your feed' });
  await screen.findByText('A paper');
  expect(within(row).queryByText(/OCR releases/)).not.toBeInTheDocument();
  fireEvent.click(within(row).getByRole('button', { name: 'Edit feed' }));
  // Popular topics show as cards on the pop-up's first tab, linking to their page.
  const follow = await screen.findByRole('button', { name: 'Follow OCR releases' });
  expect(follow).toHaveAttribute('aria-pressed', 'false');
  const card = follow.closest('li')!;
  expect(card).toHaveTextContent('5 followers');
  const link = within(card).getByRole('link', { name: 'OCR releases' });
  expect(link).toHaveAttribute('href', '/topics/23-ocr-releases');
  fireEvent.click(follow);
  expect(follow).toHaveAttribute('aria-pressed', 'true');
  expect(follow).toHaveTextContent('Following');
  expect(screen.getByRole('tab', { name: TOPICS_TAB })).toHaveTextContent('1');
});

it('follows the popular topics a visitor picked before signing in', async () => {
  sessionStorage.setItem('pwc:following-pending-topic-follows', JSON.stringify([23]));
  const follow = vi.spyOn(researchApi, 'followTopic').mockResolvedValue({ ...topic, id: 23, text: 'OCR releases' });
  renderFeed();
  await waitFor(() => expect(follow).toHaveBeenCalledWith(23));
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-topic-follows')).toBeNull());
});

it('keeps a guest on the topic they picked while its follow saves after sign-in', async () => {
  sessionStorage.setItem('pwc:following-pending-topic-follows', JSON.stringify([23]));
  const ocr = { ...topic, id: 23, text: 'OCR releases' };
  let save!: () => void;
  vi.spyOn(researchApi, 'followTopic').mockImplementation(() => new Promise(resolve => {
    save = () => {
      vi.mocked(researchApi.topics).mockResolvedValue([ocr]);
      resolve(ocr);
    };
  }));
  renderFeed('/following?topic=23');
  await waitFor(() => expect(researchApi.followTopic).toHaveBeenCalledWith(23));
  await waitFor(() => expect(researchApi.topics).toHaveBeenCalled());
  await waitFor(() => expect(researchApi.following).toHaveBeenCalled());
  expect(researchApi.following).not.toHaveBeenCalledWith(0, expect.objectContaining({ topicIds: [] }));
  save();
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-topic-follows')).toBeNull());
  await waitFor(() => expect(researchApi.topics).toHaveBeenCalledTimes(2));
  expect(researchApi.following).not.toHaveBeenCalledWith(0, expect.objectContaining({ topicIds: [] }));
  expect(researchApi.following).toHaveBeenLastCalledWith(0, expect.objectContaining({ topicIds: [23] }));
});
it('keeps a guest on the task they picked while its follow saves after sign-in', async () => {
  sessionStorage.setItem('pwc:following-pending-follows', JSON.stringify([{ kind: 'task', id: '862', name: 'Auto-Research' }]));
  let save!: () => void;
  vi.spyOn(researchApi, 'setFollow').mockImplementation(() => new Promise(resolve => {
    save = () => {
      vi.mocked(researchApi.follows).mockResolvedValue([{ kind: 'task', entity_id: 862, name: 'Auto-Research',
        url: '/tasks/auto-research', created_at: '2026-11-28T00:00:00Z' }]);
      resolve(undefined);
    };
  }));
  renderFeed('/following?follow=task:862');
  await waitFor(() => expect(researchApi.setFollow).toHaveBeenCalledWith('task', '862', true));
  await waitFor(() => expect(researchApi.follows).toHaveBeenCalled());
  await waitFor(() => expect(researchApi.following).toHaveBeenCalled());
  expect(researchApi.following).not.toHaveBeenCalledWith(0, expect.objectContaining({ follows: [] }));
  save();
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-follows')).toBeNull());
  await waitFor(() => expect(researchApi.follows).toHaveBeenCalledTimes(2));
  expect(researchApi.following).not.toHaveBeenCalledWith(0, expect.objectContaining({ follows: [] }));
  expect(researchApi.following).toHaveBeenLastCalledWith(0, expect.objectContaining({ follows: ['task:862'] }));
});

it('explains a refused popular-topic pick after sign-in instead of offering a retry', async () => {
  sessionStorage.setItem('pwc:following-pending-topic-follows', JSON.stringify([23]));
  const body = JSON.stringify({ detail: 'You can follow up to 10 topics' });
  vi.spyOn(researchApi, 'followTopic').mockRejectedValue(new ApiError(new Response(body, { status: 409 }), body));
  renderFeed();
  expect(await screen.findByText(/Could not follow the popular topics you picked: You can follow up to 10 topics/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  expect(sessionStorage.getItem('pwc:following-pending-topic-follows')).toBeNull();
});
it('keeps popular topics a visitor picked when following them fails, and retries', async () => {
  sessionStorage.setItem('pwc:following-pending-topic-follows', JSON.stringify([23, 24]));
  const follow = vi.spyOn(researchApi, 'followTopic')
    .mockResolvedValueOnce({ ...topic, id: 23 }).mockRejectedValueOnce(new Error('down'))
    .mockResolvedValueOnce({ ...topic, id: 24 });
  renderFeed();
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  await waitFor(() => expect(sessionStorage.getItem('pwc:following-pending-topic-follows')).toBeNull());
  expect(follow).toHaveBeenLastCalledWith(24);
  expect(follow).toHaveBeenCalledTimes(3);
});

// Lazy thumbnails below the first cards watch for visibility.
beforeEach(() => vi.stubGlobal('IntersectionObserver', class { observe() {} unobserve() {} disconnect() {} }));
afterEach(() => vi.unstubAllGlobals());
const trendingPapers = Array.from({ length: 8 }, (_, i) => ({ ...paper, id: String(i + 1), arxiv_id: `2610.1000${i}`, title: `Trending ${i + 1}` }));
const featured = [
  { id: 13, text: 'speculative decoding', label: null, creator: null, followers: 4, week_papers: 7,
    follower_avatars: [{ username: 'alice', avatar_url: 'https://huggingface.co/api/users/alice/avatar?redirect=true' }],
    top_paper: { id: 5, arxiv_id: '2611.00001', title: 'Faster drafts' } },
  { id: 14, text: 'agent swarms', label: null, creator: null, followers: 3 },
  { id: 15, text: 'computer vision', label: null, creator: null, followers: 2 },
  { id: 16, text: 'ocr releases', label: null, creator: null, followers: 1 },
];
it('shows the most followed topics above the trending feed with this week\'s papers', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.topics).mockResolvedValue([{ ...topic, id: 14, text: 'agent swarms', is_creator: false }]);
  vi.mocked(researchApi.featuredTopics).mockResolvedValue(featured);
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  const cards = await within(row).findAllByRole('listitem');
  expect(cards).toHaveLength(4);
  expect(within(cards[0]).getByRole('link', { name: 'Speculative decoding' })).toHaveAttribute('href', '/topics/13-speculative-decoding');
  expect(cards[0]).toHaveTextContent('4 followers');
  expect(cards[0]).toHaveTextContent('7 new papers this week');
  expect(within(cards[0]).getByRole('link', { name: 'Faster drafts' })).toHaveAttribute('href', '/paper/2611.00001');
  expect(await within(cards[1]).findByRole('link', { name: /Following/ })).toHaveAttribute('href', '/following?topic=14');
  // An avatar that fails to load shows the follower's initial instead.
  fireEvent.error(cards[0].querySelector('img.topic-avatar')!);
  expect(cards[0]).toHaveTextContent('A');
  expect(cards[0].querySelector('img.topic-avatar')).toBeNull();
});
it('paints last visit\'s popular topics at once, before follow state or the request return', async () => {
  localStorage.setItem('pwc:featured-topics', JSON.stringify({ at: Date.now(), topics: featured }));
  vi.mocked(researchApi.featuredTopics).mockReturnValue(new Promise(() => {}));
  vi.mocked(researchApi.topics).mockReturnValue(new Promise(() => {}));
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  expect(within(row).getAllByRole('listitem')).toHaveLength(4);
  // Until the account's topics load, no card offers Follow or Following.
  expect(within(row).queryByRole('button', { name: 'Follow Speculative decoding' })).not.toBeInTheDocument();
  expect(row.querySelectorAll('.home-topic-follow.is-pending')).toHaveLength(4);
  expect(within(row).queryByRole('link', { name: /Following/ })).not.toBeInTheDocument();
});
it('invites guests to follow a hand-picked topic after the sixth trending paper', async () => {
  auth.user = null;
  vi.mocked(papersApi.list).mockResolvedValue({ count: 8, results: trendingPapers, next_page: null, previous_page: null });
  vi.mocked(researchApi.featuredTopics).mockResolvedValue(featured);
  const { container } = renderFeed('/');
  const card = await screen.findByRole('region', { name: 'Get a feed for your research' });
  const items = [...container.querySelectorAll('.paper-list > *')];
  expect(items.indexOf(card)).toBe(6);
  expect([...card.querySelectorAll('.topic-dialog-chip')].map(chip => chip.textContent)).toEqual([
    'Recursive Self-Improvement', 'OCR releases', 'Small language models (<4B)', 'Auto-Research',
    'Decision Models', 'Deep Research Agents',
  ]);
  fireEvent.click(within(card).getByRole('button', { name: 'OCR releases' }));
  expect(sessionStorage.getItem('pwc:following-pending-topic-follows')).toBe('[23]');
  expect(login.hfLoginUrl).toHaveBeenCalledWith('/following?topic=23');
  expect(researchApi.follows).not.toHaveBeenCalled();
});
it('lets guests follow a hand-picked task from the card', async () => {
  auth.user = null;
  vi.mocked(papersApi.list).mockResolvedValue({ count: 8, results: trendingPapers, next_page: null, previous_page: null });
  renderFeed('/');
  const card = await screen.findByRole('region', { name: 'Get a feed for your research' });
  fireEvent.click(within(card).getByRole('button', { name: 'Auto-Research' }));
  expect(JSON.parse(sessionStorage.getItem('pwc:following-pending-follows') ?? '[]'))
    .toEqual([{ kind: 'task', id: '862', name: 'Auto-Research' }]);
  expect(login.hfLoginUrl).toHaveBeenCalledWith('/following?follow=task:862');
});
it('disables the row\'s Follow at the topic limit', async () => {
  vi.mocked(researchApi.featuredTopics).mockResolvedValue(featured);
  vi.mocked(researchApi.topics).mockResolvedValue(Array.from({ length: 10 }, (_, i) => ({ ...topic, id: 200 + i, text: `topic ${i}` })));
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  const follow = await within(row).findByRole('button', { name: 'Follow Speculative decoding' });
  await waitFor(() => expect(follow).toBeDisabled());
  expect(follow).toHaveAttribute('title', expect.stringContaining('the most allowed'));
});
it('does not keep a refused row follow for a later retry', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.featuredTopics).mockResolvedValue(featured);
  const body = JSON.stringify({ detail: 'You can follow up to 10 topics' });
  vi.spyOn(researchApi, 'followTopic').mockRejectedValue(new ApiError(new Response(body, { status: 409 }), body));
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  fireEvent.click(await within(row).findByRole('button', { name: 'Follow Speculative decoding' }));
  expect(await within(row).findByRole('alert')).toHaveTextContent('Could not follow');
  expect(sessionStorage.getItem('pwc:following-pending-topic-follows')).toBeNull();
});
it('follows a popular topic from the row above the feed and opens it on Following', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(papersApi.list).mockResolvedValue({ count: 8, results: trendingPapers, next_page: null, previous_page: null });
  vi.mocked(researchApi.featuredTopics).mockResolvedValue(featured);
  vi.spyOn(researchApi, 'followTopic').mockImplementation(async () => {
    vi.mocked(researchApi.topics).mockResolvedValue([{ ...topic, id: 13, text: 'speculative decoding', is_creator: false }]);
    return undefined as never;
  });
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  fireEvent.click(await within(row).findByRole('button', { name: 'Follow Speculative decoding' }));
  await waitFor(() => expect(researchApi.followTopic).toHaveBeenCalledWith(13));
  expect(await screen.findByText('A paper')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /^following/ })).toHaveClass('active');
  // The new topic's bubble stays selected, and the empty-account pop-up does not open.
  expect(screen.getByRole('link', { name: /speculative decoding/i })).toHaveAttribute('aria-current', 'true');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: 'Most followed' })).not.toBeInTheDocument();
});
const popularFollows = [
  { kind: 'task' as const, entity_id: 11, name: 'Robotics', url: '/tasks/robotics', followers: 36, week_papers: 31,
    follower_avatars: [], top_paper: { id: 6, arxiv_id: '2611.00002', title: 'Robot hands' } },
  { kind: 'method' as const, entity_id: 7, name: 'GRPO', url: '/methods/grpo', followers: 3, week_papers: 0,
    follower_avatars: [], top_paper: null },
];
it('mixes the most followed tasks, methods and topics in one row, most followed first', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([{ kind: 'method', entity_id: 7, name: 'GRPO', url: '/methods/grpo',
    created_at: '2026-11-01T00:00:00Z' }]);
  vi.mocked(researchApi.featuredTopics).mockResolvedValue(featured);
  vi.mocked(researchApi.popularFollows).mockResolvedValue(popularFollows);
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  await waitFor(() => expect(within(row).getAllByRole('listitem')).toHaveLength(6));
  const cards = within(row).getAllByRole('listitem');
  expect(cards.map(card => card.querySelector('.home-topic-title')?.textContent)).toEqual(
    ['Robotics', 'Speculative decoding', 'GRPO', 'Agent swarms', 'Computer vision', 'Ocr releases']);
  expect(cards.map(card => card.querySelector('.home-topic-kind')?.textContent)).toEqual(
    ['Task', 'Topic', 'Method', 'Topic', 'Topic', 'Topic']);
  expect(within(cards[0]).getByRole('link', { name: 'Robotics' })).toHaveAttribute('href', '/tasks/robotics');
  expect(cards[0]).toHaveTextContent('31 new papers this week');
  expect(await within(cards[2]).findByRole('link', { name: /Following/ })).toHaveAttribute('href', '/following?follow=method:7');
});
it('follows a popular task from the row and opens it on Following', async () => {
  vi.mocked(researchApi.follows).mockResolvedValue([]);
  vi.mocked(researchApi.popularFollows).mockResolvedValue(popularFollows);
  vi.spyOn(researchApi, 'setFollow').mockImplementation(async () => {
    vi.mocked(researchApi.follows).mockResolvedValue([{ kind: 'task', entity_id: 11, name: 'Robotics', url: '/tasks/robotics',
      created_at: '2026-11-24T00:00:00Z' }]);
  });
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  fireEvent.click(await within(row).findByRole('button', { name: 'Follow Robotics' }));
  await waitFor(() => expect(researchApi.setFollow).toHaveBeenCalledWith('task', 11, true));
  expect(await screen.findByText('A paper')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /^following/ })).toHaveClass('active');
});
it('sends guests to sign in with the popular task they picked', async () => {
  auth.user = null;
  vi.mocked(researchApi.popularFollows).mockResolvedValue(popularFollows);
  renderFeed('/');
  const row = await screen.findByRole('region', { name: 'Most followed' });
  fireEvent.click(await within(row).findByRole('button', { name: 'Follow Robotics' }));
  expect(JSON.parse(sessionStorage.getItem('pwc:following-pending-follows')!)).toEqual(
    [{ kind: 'task', id: '11', name: 'Robotics' }]);
  expect(login.hfLoginUrl).toHaveBeenCalledWith('/following?follow=task:11');
});
it('keeps the trending card dismissed', async () => {
  auth.user = null;
  vi.mocked(papersApi.list).mockResolvedValue({ count: 8, results: trendingPapers, next_page: null, previous_page: null });
  const view = renderFeed('/');
  const card = await screen.findByRole('region', { name: 'Get a feed for your research' });
  fireEvent.click(within(card).getByRole('button', { name: 'Dismiss' }));
  expect(screen.queryByRole('region', { name: 'Get a feed for your research' })).not.toBeInTheDocument();
  view.unmount();
  renderFeed('/');
  await screen.findByText('Trending 8');
  expect(screen.queryByRole('region', { name: 'Get a feed for your research' })).not.toBeInTheDocument();
});
it('badges the following tab New when papers arrived since the last visit, and not the invitation', async () => {
  localStorage.setItem('pwc:following-last-seen', '2026-11-09T08:00:00.000Z');
  vi.mocked(researchApi.followingNewCount).mockResolvedValue({ count: 12 });
  vi.mocked(papersApi.list).mockResolvedValue({ count: 8, results: trendingPapers, next_page: null, previous_page: null });
  renderFeed('/');
  const tab = await screen.findByRole('button', { name: 'following New' });
  expect(researchApi.followingNewCount).toHaveBeenCalledWith('2026-11-09T08:00:00.000Z');
  expect(screen.queryByRole('region', { name: 'Get a feed for your research' })).not.toBeInTheDocument();
  fireEvent.click(tab);
  await screen.findByText('A paper');
  expect(screen.getByRole('button', { name: 'following New' })).toBeInTheDocument();
  expect(localStorage.getItem('pwc:following-last-seen')).not.toBe('2026-11-09T08:00:00.000Z');
});
it('marks papers added since the last visit without a banner', async () => {
  localStorage.setItem('pwc:following-last-seen', '2026-11-09T08:00:00.000Z');
  vi.mocked(researchApi.followingNewCount).mockResolvedValue({ count: 1 });
  const entry = (id: string, title: string, added_at: string) => ({ paper: { ...paper, id, arxiv_id: `2611.0000${id}`, title },
    paper_key: `paper:${id}`, title, url: `/paper/${id}`, summary: '', published: paper.published, reasons: ['Task'], scores: [], added_at });
  vi.mocked(researchApi.following).mockResolvedValue([
    entry('1', 'Old paper', '2026-11-08T08:00:00Z'), entry('2', 'Fresh paper', '2026-11-10T08:00:00Z'),
  ]);
  const { container } = renderFeed();
  await screen.findByText('Fresh paper');
  // New papers come first, once each.
  await waitFor(() => expect([...container.querySelectorAll('.paper-card .paper-title')].map(title => title.textContent))
    .toEqual(['Fresh paper', 'Old paper']));
  const chips = [...container.querySelectorAll('.paper-card')].map(card => !!card.querySelector('.paper-new-chip'));
  expect(chips).toEqual([true, false]);
  expect(researchApi.following).toHaveBeenCalledWith(0, expect.objectContaining({ addedAfter: '2026-11-09T08:00:00.000Z' }), 100);
  expect(screen.queryByText(/since your last visit/)).not.toBeInTheDocument();
  // The tab keeps its badge while Following is open.
  expect(await screen.findByRole('button', { name: 'following New' })).toBeInTheDocument();
});
it('keeps the badge and New marks for the rest of the visit, and moves on after it', async () => {
  const lastVisit = new Date(Date.now() - 2 * 24 * 3600 * 1000).toISOString();
  localStorage.setItem('pwc:following-last-seen', lastVisit);
  vi.mocked(researchApi.followingNewCount).mockResolvedValue({ count: 3 });
  const first = renderFeed('/following');
  await screen.findByText('A paper');
  const visitStart = localStorage.getItem('pwc:following-last-seen');
  expect(visitStart).not.toBe(lastVisit);
  expect(localStorage.getItem('pwc:following-new-since')).toBe(lastVisit);
  first.unmount();
  // Back on the homepage, and on Following again, papers stay new since the last visit.
  const home = renderFeed('/');
  expect(await screen.findByRole('button', { name: 'following New' })).toBeInTheDocument();
  home.unmount();
  vi.mocked(researchApi.followingNewCount).mockClear();
  renderFeed('/following');
  await screen.findByText('A paper');
  expect(await screen.findByRole('button', { name: 'following New' })).toBeInTheDocument();
  expect(researchApi.followingNewCount).toHaveBeenCalledWith(lastVisit);
  expect(localStorage.getItem('pwc:following-last-seen')).toBe(visitStart);
  cleanup();
  // An hour after the visit began, the next one counts from it.
  localStorage.setItem('pwc:following-last-seen', new Date(Date.now() - 2 * 3600 * 1000).toISOString());
  const ended = localStorage.getItem('pwc:following-last-seen');
  vi.mocked(researchApi.followingNewCount).mockClear();
  renderFeed('/');
  await waitFor(() => expect(researchApi.followingNewCount).toHaveBeenCalledWith(ended));
});
it('pins only the selected bubble\'s new papers while switching bubbles', async () => {
  localStorage.setItem('pwc:following-last-seen', '2026-11-09T08:00:00.000Z');
  vi.mocked(researchApi.followingNewCount).mockResolvedValue({ count: 1 });
  const entry = (id: string, title: string, added_at: string) => ({ paper: { ...paper, id, arxiv_id: `2611.0000${id}`, title },
    paper_key: `paper:${id}`, title, url: `/paper/${id}`, summary: '', published: paper.published, reasons: ['Task'], scores: [], added_at });
  let releasePinned: () => void = () => {};
  vi.mocked(researchApi.following).mockImplementation(async (_offset, filters) => {
    if (filters?.addedAfter && filters.follows?.length) {
      await new Promise<void>(resolve => { releasePinned = resolve; });
      return [];
    }
    if (filters?.addedAfter) return [entry('2', 'Fresh paper', '2026-11-10T08:00:00Z')];
    return filters?.follows?.length ? [entry('3', 'Bubble paper', '2026-11-01T08:00:00Z')]
      : [entry('1', 'Old paper', '2026-11-08T08:00:00Z'), entry('2', 'Fresh paper', '2026-11-10T08:00:00Z')];
  });
  const { container } = renderFeed();
  await waitFor(() => expect(container.querySelector('.paper-card .paper-title')).toHaveTextContent('Fresh paper'));
  fireEvent.click(screen.getByRole('link', { name: /^Task/ }));
  await screen.findByText('Bubble paper');
  expect(screen.queryByText('Fresh paper')).not.toBeInTheDocument();
  releasePinned();
});
it('starts counting from the first homepage visit', async () => {
  renderFeed('/');
  await screen.findByText('No papers in this window.');
  await waitFor(() => expect(localStorage.getItem('pwc:following-last-seen')).not.toBeNull());
  expect(researchApi.followingNewCount).not.toHaveBeenCalled();
});

it('reopens Edit feed as it was on Back from a page a link in it opened', async () => {
  function TaskPage() {
    const navigate = useNavigate();
    return <button type="button" onClick={() => navigate(-1)}>Back</button>;
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  window.history.pushState(null, '', '/following');
  render(<QueryClientProvider client={client}><BrowserRouter><Routes>
    <Route path="/following" element={<FollowingView />} /><Route path="/tasks/:slug" element={<TaskPage />} />
  </Routes></BrowserRouter></QueryClientProvider>);
  fireEvent.click(await screen.findByRole('button', { name: 'Edit feed' }));
  fireEvent.mouseDown(await screen.findByRole('tab', { name: /Tasks, methods/ }));
  const chip = await screen.findByRole('button', { name: 'Task' });
  fireEvent.click(chip);
  expect(chip).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(screen.getByRole('link', { name: 'Open the Task page' }));
  expect(await screen.findByRole('button', { name: 'Back' })).toBeInTheDocument();
  expect(window.location.pathname).toBe('/tasks/task');
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  expect(await screen.findByRole('dialog')).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: /Tasks, methods/ })).toHaveAttribute('aria-selected', 'true');
  expect(await screen.findByRole('button', { name: 'Task' })).toHaveAttribute('aria-pressed', 'false');
  // Closing it forgets that state, so the next Back to this page leaves it closed.
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(window.history.state.pwcTopicDialog).toBeUndefined();
});

it('reuses the early trending request with the bookmarked date filters', async () => {
  const client = new QueryClient();
  vi.mocked(papersApi.list).mockResolvedValue({ count: 1, results: [paper], next_page: null, previous_page: null });
  await client.prefetchInfiniteQuery(trendingFeed({ startDate: '2026-10-10' }));
  render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/?start_date=2026-10-10']}>
    <FeedView />
  </MemoryRouter></QueryClientProvider>);
  expect(await screen.findByText('A paper')).toBeInTheDocument();
  expect(papersApi.list).toHaveBeenCalledTimes(1);
  expect(papersApi.list).toHaveBeenCalledWith(expect.objectContaining({ page: 1, start_date: '2026-10-10' }));
});

it('shows working paper links while the homepage route downloads', async () => {
  const client = new QueryClient();
  vi.mocked(papersApi.list).mockResolvedValue({ count: 1, results: [paper], next_page: null, previous_page: null });
  const view = (content: React.ReactNode) => (
    <QueryClientProvider client={client}><MemoryRouter initialEntries={['/?time=all_time']}>
      {content}
    </MemoryRouter></QueryClientProvider>
  );
  const { rerender } = render(view(<TrendingPreview />));
  expect(await screen.findByRole('link', { name: paper.title })).toHaveAttribute('href', '/paper/2610.12345');
  rerender(view(<FeedView />));
  expect(await screen.findByText(paper.title)).toBeInTheDocument();
  expect(papersApi.list).toHaveBeenCalledTimes(1);
});
