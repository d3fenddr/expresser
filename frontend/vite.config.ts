import { cpSync, existsSync } from 'node:fs'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const demo = loadEnv(mode, process.cwd()).VITE_DEMO_MODE === 'true'
  const localCrests = !demo && (process.env.VITE_LOCAL_CRESTS ?? String(existsSync('public/crests'))) === 'true'
  return {
    // Only the two flags below belong in browser code. The proxy target stays server-side.
    envPrefix: [],
    define: {
      __EXPRESSER_DEMO__: JSON.stringify(demo),
      'import.meta.env.VITE_DEMO_MODE': JSON.stringify(String(demo)),
      'import.meta.env.VITE_LOCAL_CRESTS': JSON.stringify(String(localCrests)),
    },
    server: {
      host: '127.0.0.1',
      proxy: demo ? undefined : {
        '/api': {
          target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
          // Preserve the browser host so the development API can compare it with Origin.
          changeOrigin: false,
        },
      },
    },
    // Publish only the allowlisted assets. Private crests stay out of demo builds.
    build: { copyPublicDir: false, assetsInlineLimit: 0 },
    plugins: [{
      name: 'expresser-public-assets',
      // Exclude the glob itself before Vite resolves or emits any private image files.
      enforce: 'pre',
      transform(_code, id) {
        if (!localCrests && id.endsWith('/src/localCrests.ts')) return 'export default {}'
      },
    }, {
      name: 'expresser-copy-assets',
      apply: 'build',
      writeBundle({ dir }) {
        for (const name of ['licenses', 'mark.svg']) cpSync('public/' + name, dir + '/' + name, { recursive: true })
        if (demo) cpSync('demo-pages.headers', dir + '/_headers')
        if (localCrests) {
          cpSync('public/crests', dir + '/crests', { recursive: true, filter: path => !path.endsWith('.txt') })
        }
      },
    }],
  }
})
