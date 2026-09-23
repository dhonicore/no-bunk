import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/react';
import { useDocumentTitle } from '../lib/useDocumentTitle';

function Probe({ title }: { title: string }) {
  useDocumentTitle(title);
  return null;
}

describe('useDocumentTitle', () => {
  it('sets a scoped tab title while mounted', () => {
    const previous = document.title;
    const { unmount } = render(<Probe title="History" />);
    expect(document.title).toBe('History · NoBunk');
    unmount();
    expect(document.title).toBe(previous);
  });

  it('falls back to the product name for an empty title', () => {
    render(<Probe title="" />);
    expect(document.title).toBe('NoBunk');
  });
});
