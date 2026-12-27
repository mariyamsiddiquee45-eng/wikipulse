// Run before the first paint, even on a deep link. No inline script required by CSP.
{
  let dark = window.matchMedia('(prefers-color-scheme: dark)').matches
  try {
    const saved = localStorage.getItem('wikipulse-theme')
    if (saved === 'dark' || saved === 'light') dark = saved === 'dark'
  } catch {
    // A browser blocking storage can still use the system preference.
  }
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
}
