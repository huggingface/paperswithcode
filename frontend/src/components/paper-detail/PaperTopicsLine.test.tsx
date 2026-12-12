import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { researchApi } from '@/lib/api/research';
import { PaperTopicsLine } from './PaperTopicsLine';

function renderLine() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>
    <PaperTopicsLine paperId="134571" />
  </MemoryRouter></QueryClientProvider>);
}

afterEach(() => vi.restoreAllMocks());

describe('PaperTopicsLine', () => {
  it('links each topic the paper is featured in with its followers', async () => {
    const topics = vi.spyOn(researchApi, 'paperTopics').mockResolvedValue([
      { id: 13, text: 'agent swarms and collaborations', label: null, followers: 29 },
      { id: 101, text: 'long free text', label: 'Efficient multi-agent systems', followers: 1 },
    ]);
    renderLine();
    expect(await screen.findByRole('link', { name: 'Agent swarms and collaborations' }))
      .toHaveAttribute('href', '/topics/13-agent-swarms-and-collaborations');
    expect(screen.getByText('Featured in')).toBeInTheDocument();
    expect(screen.getByText(/29 followers/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Efficient multi-agent systems' }))
      .toHaveAttribute('href', '/topics/101-efficient-multi-agent-systems');
    expect(screen.getByText('1 follower')).toBeInTheDocument();
    expect(topics).toHaveBeenCalledWith('134571');
  });

  it('renders nothing when the paper is in no topic', async () => {
    const topics = vi.spyOn(researchApi, 'paperTopics').mockResolvedValue([]);
    const { container } = renderLine();
    await vi.waitFor(() => expect(topics).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
