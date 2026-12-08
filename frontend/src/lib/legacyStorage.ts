// The app was called PriceWatch before it was renamed to Dropkeep. Move browser settings
// saved under the old key names (token, theme, notifications) so nobody is signed out.
// Imported first in main.tsx, before any module reads localStorage.
try {
  for (const key of Object.keys(localStorage)) {
    if (!key.startsWith('pricewatch.')) continue
    const renamed = `dropkeep.${key.slice('pricewatch.'.length)}`
    const value = localStorage.getItem(key)
    if (value !== null && localStorage.getItem(renamed) === null) localStorage.setItem(renamed, value)
    localStorage.removeItem(key)
  }
} catch {
  // Storage can be blocked (private mode, strict settings); the app works without it.
}
