type Catalogue = Record<string, string>;
type Language = {
  name: string;
  flag: string;
  notice: string;
  apply: string;
  load: () => Promise<Catalogue>;
};

export const languages: Record<string, Language> = {
  en: { name: 'English', flag: 'gb', apply: 'Apply', load: async () => ({}),
    notice: 'The interface was designed in English. Some labels and layouts may look less polished in other languages.' },
  es: { name: 'Español', flag: 'es', apply: 'Aplicar', load: async () => (await import('./locales/es.json')).default,
    notice: 'La interfaz se diseñó en inglés. En otros idiomas, algunos textos pueden encajar peor en la pantalla.' },
  pt: { name: 'Português', flag: 'pt', apply: 'Aplicar', load: async () => (await import('./locales/pt.json')).default,
    notice: 'A interface foi concebida em inglês. Noutras línguas, alguns textos podem não se ajustar tão bem ao ecrã.' },
  fr: { name: 'Français', flag: 'fr', apply: 'Appliquer', load: async () => (await import('./locales/fr.json')).default,
    notice: 'L’interface a été conçue en anglais. Dans les autres langues, certains libellés peuvent moins bien s’intégrer à la mise en page.' },
  de: { name: 'Deutsch', flag: 'de', apply: 'Übernehmen', load: async () => (await import('./locales/de.json')).default,
    notice: 'Die Oberfläche wurde für Englisch gestaltet. In anderen Sprachen passen manche Beschriftungen möglicherweise weniger gut ins Layout.' },
  nl: { name: 'Nederlands', flag: 'nl', apply: 'Toepassen', load: async () => (await import('./locales/nl.json')).default,
    notice: 'De interface is ontworpen voor het Engels. In andere talen passen sommige teksten mogelijk minder goed in de lay-out.' },
  ro: { name: 'Română', flag: 'ro', apply: 'Aplică', load: async () => (await import('./locales/ro.json')).default,
    notice: 'Interfața a fost proiectată pentru limba engleză. În alte limbi, este posibil ca unele texte să nu se încadreze la fel de bine pe ecran.' },
};

let messages: Catalogue = {};
const endpoint = '/api/system/language';

export async function initialiseLanguage() {
  let code = 'en';
  messages = {};
  try {
    const response = await fetch(endpoint, { cache: 'no-store', signal: AbortSignal.timeout(2000) });
    if (response.ok) {
      const { language } = await response.json();
      if (Object.prototype.hasOwnProperty.call(languages, language)) {
        messages = await languages[language].load();
        code = language;
      }
    }
  } catch { /* Standalone apps start in English. */ }
  document.documentElement.lang = code;
}

export async function saveLanguage(language: string) {
  const response = await fetch(endpoint, {
    method: 'POST', signal: AbortSignal.timeout(5000), headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ language }),
  });
  if (!response.ok || (await response.json()).language !== language) throw new Error('Unable to save language.');
}

export function translate(message: string, ...values: unknown[]): string {
  const catalogue = messages;
  if (document.documentElement.lang === 'en' && !values.length) return message;
  const key = message.trim();
  const translated = catalogue && Object.prototype.hasOwnProperty.call(catalogue, key)
    ? message.replace(key, () => catalogue[key]) : message;
  if (!values.length) return translated;
  return translated.replace(/\{(\d+)\}/g, (match, index) => index < values.length ? String(values[index]) : match);
}
