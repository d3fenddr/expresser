const names: Record<string, string> = {
  'FC Internazionale Milano': 'Inter',
  Internazionale: 'Inter',
  'Inter Milan': 'Inter',
  'Club Atletico de Madrid': 'Atletico Madrid',
  'RCD Espanyol de Barcelona': 'Espanyol',
  'RC Deportivo La Coruna': 'Deportivo La Coruna',
  'RC Celta de Vigo': 'Celta Vigo',
  'Real Sociedad de Futbol': 'Real Sociedad',
  'Real Betis Balompie': 'Real Betis',
  'Rayo Vallecano de Madrid': 'Rayo Vallecano',
  'Real Racing Club de Santander': 'Racing Santander',
  'Sport Lisboa e Benfica': 'Benfica',
  'SL Benfica': 'Benfica',
  'Sporting Clube de Portugal': 'Sporting CP',
  'Sporting Clube de Braga': 'Braga',
  'Sporting Braga': 'Braga',
  'CF Estrela da Amadora': 'Estrela Amadora',
  'Vitoria Guimaraes': 'Vitoria Guimaraes',
  'GD Estoril Praia': 'Estoril',
  '1. FSV Mainz 05': 'Mainz 05',
  'Bayer 04 Leverkusen': 'Bayer Leverkusen',
  'TSG Hoffenheim': 'Hoffenheim',
  'Wolverhampton Wanderers': 'Wolves',
  'Brighton & Hove Albion': 'Brighton',
  'Paris Saint-Germain': 'PSG',
  'Olympique Lyonnais': 'Lyon',
  'Olympique de Marseille': 'Marseille',
  'Olympique Marseille': 'Marseille',
  'RC Strasbourg Alsace': 'Strasbourg',
  'Stade Brestois 29': 'Brest',
  'Stade Rennais FC 1901': 'Rennes',
  'Stade Rennais': 'Rennes',
  'Racing Club de Lens': 'Lens',
  'ACF Fiorentina': 'Fiorentina',
  'Atalanta BC': 'Atalanta',
  'Parma Calcio 1913': 'Parma',
  'Bologna FC 1909': 'Bologna',
  'FK Crvena Zvezda': 'Red Star Belgrade',
  'SV Grossefehn': 'France',
  'Georgien U21': 'Georgia',
}
const acronyms =
  /^(?:(?:1\. )?(?:AFC|FC|CF|CFC|SC|SFC|CD|RCD|RSC|RC|UD|US|UC|SSC|SS|SV|VfL|VfB|SK|FK|NK|GNK|KRC|CA) )+| (?:AFC|FC|CF|CFC|SC|BC|OSC|SCO|HSC)$/g

export function latinName(name: string) {
  return name
    .replace(
      /[ßẞłŁøØđĐðÐþÞæÆœŒı]/g,
      (letter) =>
        ({
          ß: 'ss',
          ẞ: 'SS',
          ł: 'l',
          Ł: 'L',
          ø: 'o',
          Ø: 'O',
          đ: 'd',
          Đ: 'D',
          ð: 'd',
          Ð: 'D',
          þ: 'th',
          Þ: 'Th',
          æ: 'ae',
          Æ: 'AE',
          œ: 'oe',
          Œ: 'OE',
          ı: 'i',
        })[letter] || letter,
    )
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .replace(/[’‘]/g, "'")
    .replace(/[–—]/g, '-')
    .replace(/[^a-zA-Z0-9 .&'()/+-]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

export function clubName(name?: string) {
  if (!name) return ''
  const base = latinName(name).replace(/ \([A-Z]{3}\)$/, '')
  const simplified = base.replace(acronyms, '').trim()
  return names[base] || names[simplified] || simplified || base
}

export function clubMatches(name: string | undefined, term: string) {
  if (!name) return false
  const original = name.toLowerCase()
  const simple = latinName(term).toLowerCase()
  return (
    original.includes(term.toLowerCase()) ||
    (!!simple && [latinName(name), clubName(name)].some((label) => label.toLowerCase().includes(simple)))
  )
}

export function monogram(name: string) {
  const words = clubName(name).toUpperCase().replace(/\s+\d+$/, '').match(/[A-Z0-9]+/g)
  if (!words?.length) return '?'
  return words.length > 1 ? words[0][0] + words[1][0] : words[0].slice(0, 2)
}
