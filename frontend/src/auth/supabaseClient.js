import { createClient } from '@supabase/supabase-js';

// Create React App inlines these at build time, so a change needs a rebuild.
const url = process.env.REACT_APP_SUPABASE_URL;
const anonKey = process.env.REACT_APP_SUPABASE_ANON_KEY;

/**
 * Whether accounts are switched on.
 *
 * With no Supabase keys the app runs exactly as it did before — one local,
 * anonymous user — so the project stays runnable while the Supabase project
 * is being set up.
 */
export const authEnabled = Boolean(url && anonKey);

/**
 * The anon key is safe in the browser *because* Row Level Security is on.
 * If RLS were ever disabled on a table, this key would read every row in it.
 */
export const supabase = authEnabled
  ? createClient(url, anonKey, {
      auth: {
        persistSession: true,
        autoRefreshToken: true,
        detectSessionInUrl: true,
      },
    })
  : null;
