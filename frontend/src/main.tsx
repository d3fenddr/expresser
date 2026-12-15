import { createRoot } from 'react-dom/client'
import App from './App'
import './style.css'
import './dashboard.css'

try {
  const theme = localStorage.getItem('expresser-theme')
  document.documentElement.dataset.theme =
    theme === 'light' || (theme === 'system' && matchMedia('(prefers-color-scheme: light)').matches)
      ? 'light' : 'dark'
} catch {
  document.documentElement.dataset.theme = 'dark'
}

createRoot(document.getElementById('root')!).render(<App />)
