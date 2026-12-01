// jest-dom adds custom matchers such as toBeInTheDocument().
import '@testing-library/jest-dom';

// The jsdom build bundled with react-scripts 5 predates TextEncoder /
// TextDecoder being globals, but react-router 7 expects them. Polyfill from
// Node's util before any module that needs them is imported.
import { TextEncoder, TextDecoder } from 'util';

if (typeof global.TextEncoder === 'undefined') {
  global.TextEncoder = TextEncoder;
}
if (typeof global.TextDecoder === 'undefined') {
  global.TextDecoder = TextDecoder;
}
