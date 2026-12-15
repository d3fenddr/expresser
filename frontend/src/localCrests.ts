export default import.meta.glob<string>('./crests-dark/*.png', { eager: true, query: '?url', import: 'default' })
