import { render, screen, within } from '@testing-library/react';
import App from './App';

beforeEach(() => {
  // Welcome asks the backend for the most recent session; keep it offline so
  // the test never depends on a running server.
  global.fetch = jest.fn(() =>
    Promise.resolve({
      ok: true,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: () => Promise.resolve({ sessions: [] }),
    })
  );
});

test('renders the welcome screen with both conversation modes', async () => {
  render(<App />);
  expect(
    await screen.findByRole('heading', { name: /what's on your mind/i })
  ).toBeInTheDocument();
  expect(screen.getByText('Voice')).toBeInTheDocument();
  expect(screen.getByText('Text')).toBeInTheDocument();
});

test('navigation is labelled, not icon-only', () => {
  render(<App />);
  const nav = screen.getByRole('navigation', { name: /main/i });
  ['Home', 'History', 'Insights', 'Feedback'].forEach((label) => {
    expect(within(nav).getByText(label)).toBeInTheDocument();
  });
});
