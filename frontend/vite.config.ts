import { cpSync } from 'node:fs'
import { defineConfig } from 'vite'

export default defineConfig({
  server: { host: '127.0.0.1', proxy: { '/api': process.env.VITE_API_TARGET || 'http://127.0.0.1:8000' } },
  // Only redistribute original artwork and dependency notices. Private PNGs stay local.
  build: { copyPublicDir: false },
  plugins: [{
    name: 'expresser-public-assets',
    apply: 'build',
    writeBundle({ dir }) {
      for (const name of ['licenses', 'mark.svg']) cpSync('public/' + name, dir + '/' + name, { recursive: true })
      if (process.env.VITE_LOCAL_CRESTS === 'true') {
        cpSync('public/crests', dir + '/crests', { recursive: true, filter: path => !path.endsWith('.txt') })
      }
    },
  }],
})
