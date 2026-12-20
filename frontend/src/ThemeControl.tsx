import { useEffect, useRef } from 'react'
import { Sun, Moon, Monitor, Check } from 'lucide-react'

export const themes = [
  ['light', 'Light', Sun],
  ['dark', 'Dark', Moon],
  ['system', 'System', Monitor],
] as const
export type Theme = (typeof themes)[number][0]
export type Appearance = { theme: Theme; setTheme: (t: Theme) => void }
export function ThemeControl({ theme, setTheme }: Appearance) {
  const el = useRef<HTMLDetailsElement>(null)
  const [, label, Icon] = themes.find((t) => t[0] === theme)!
  useEffect(() => {
    function close(e: Event) {
      if (!el.current?.contains(e.target as Node)) el.current?.removeAttribute('open')
    }
    document.addEventListener('pointerdown', close)
    document.addEventListener('focusin', close)
    return () => {
      document.removeEventListener('pointerdown', close)
      document.removeEventListener('focusin', close)
    }
  }, [])
  function hide() {
    el.current?.removeAttribute('open')
    el.current?.querySelector('summary')?.focus()
  }
  return (
    <details
      className="theme-control"
      ref={el}
      onKeyDown={(e) => {
        if (e.key === 'Escape') hide()
      }}
    >
      <summary title={'Theme ' + label} aria-label={'Theme ' + label}>
        <Icon />
      </summary>
      <div>
        {themes.map(([id, name, Symbol]) => (
          <button
            key={id}
            aria-pressed={theme === id}
            onClick={() => {
              setTheme(id)
              hide()
            }}
          >
            <Symbol />
            {name}
            {theme === id && <Check />}
          </button>
        ))}
      </div>
    </details>
  )
}
