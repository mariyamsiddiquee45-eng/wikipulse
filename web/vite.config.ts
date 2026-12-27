import react from '@vitejs/plugin-react'
import type { HtmlTagDescriptor } from 'vite'
import { defineConfig, type Plugin } from 'vitest/config'

const latinFont = /^assets\/(?:dm-sans|fraunces)-latin-wght-normal-[\w-]+\.woff2$/

function preloadLatinFonts(): Plugin {
  return {
    name: 'wikipulse-preload-latin-fonts',
    apply: 'build',
    transformIndexHtml: {
      order: 'post',
      handler(html, context) {
        // Without preload the fonts arrive after the first layout and trigger a second one after paint.
        const tags: HtmlTagDescriptor[] = Object.keys(context.bundle ?? {})
          .filter((file) => latinFont.test(file))
          .map((file) => ({
            tag: 'link',
            attrs: {
              rel: 'preload',
              as: 'font',
              type: 'font/woff2',
              crossorigin: 'anonymous',
              href: `/${file}`,
            },
            injectTo: 'head',
          }))
        return { html, tags }
      },
    },
  }
}

export default defineConfig({
  plugins: [react(), preloadLatinFonts()],
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    coverage: {
      provider: 'v8',
      reporter: ['text'],
      include: ['src/edition.ts', 'src/data/**/*.ts'],
      thresholds: {
        lines: 80,
        functions: 80,
        branches: 70,
        statements: 80,
      },
    },
  },
})
