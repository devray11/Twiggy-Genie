export const CITY_NAMES = [
  "Bengaluru",
  "Mumbai",
  "Delhi",
  "Hyderabad",
  "Chennai",
  "Pune",
] as const;

export type CityName = (typeof CITY_NAMES)[number];

export interface CityTheme {
  accent: string;
  accentSoft: string;
  surfaceTint: string;
  heroGradient: string;
  badgeInk: string;
  displayFont: string;
  mood: string;
  tagline: string;
}

function cityWash(accent: string): string {
  return `linear-gradient(90deg, ${accent} 0%, ${accent} 56%, #FFFFFF 100%)`;
}

export const CITY_THEMES: Record<CityName, CityTheme> = {
  Bengaluru: {
    accent: "#7C3AED",
    accentSoft: "#EDE9FE",
    surfaceTint: "#DCFCE7",
    heroGradient: cityWash("#7C3AED"),
    badgeInk: "#FFFFFF",
    displayFont: '"Fraunces", Georgia, serif',
    mood: "garden-tech",
    tagline: "Fresh finds in India's garden city",
  },
  Mumbai: {
    accent: "#F97316",
    accentSoft: "#FFF1E8",
    surfaceTint: "#FEF3C7",
    heroGradient: cityWash("#F97316"),
    badgeInk: "#FFFFFF",
    displayFont: '"Fraunces", Georgia, serif',
    mood: "coastal-energy",
    tagline: "Fast, bright bites by the bay",
  },
  Delhi: {
    accent: "#DC2626",
    accentSoft: "#FEE2E2",
    surfaceTint: "#FFF7ED",
    heroGradient: cityWash("#DC2626"),
    badgeInk: "#FFFFFF",
    displayFont: '"Fraunces", Georgia, serif',
    mood: "royal-warmth",
    tagline: "Bold flavours from the capital",
  },
  Hyderabad: {
    accent: "#B45309",
    accentSoft: "#FEF3C7",
    surfaceTint: "#FEF3C7",
    heroGradient: cityWash("#B45309"),
    badgeInk: "#FFFFFF",
    displayFont: '"Fraunces", Georgia, serif',
    mood: "heritage-spice",
    tagline: "Royal spice, timeless comfort",
  },
  Chennai: {
    accent: "#0F766E",
    accentSoft: "#CCFBF1",
    surfaceTint: "#ECFEFF",
    heroGradient: cityWash("#0F766E"),
    badgeInk: "#FFFFFF",
    displayFont: '"Fraunces", Georgia, serif',
    mood: "coastal-classic",
    tagline: "South Indian warmth, sea-breeze fresh",
  },
  Pune: {
    accent: "#4F46E5",
    accentSoft: "#E0E7FF",
    surfaceTint: "#F8FAFC",
    heroGradient: cityWash("#4F46E5"),
    badgeInk: "#FFFFFF",
    displayFont: '"Fraunces", Georgia, serif',
    mood: "youthful-hills",
    tagline: "Easygoing plates from the hills",
  },
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isHexColor(value: unknown): value is string {
  return typeof value === "string" && /^#[\da-f]{6}$/i.test(value);
}

function normalizeTheme(value: unknown, fallback: CityTheme): CityTheme {
  if (!isRecord(value)) return fallback;

  const palette = value.accent_palette;
  const validPalette =
    Array.isArray(palette) && palette.length >= 3 && palette.every(isHexColor);
  const accent = validPalette ? palette[0] : fallback.accent;

  return {
    ...fallback,
    ...(validPalette
      ? {
          accent,
          accentSoft: `color-mix(in srgb, ${accent} 12%, white)`,
          surfaceTint: palette[2],
          heroGradient: cityWash(accent),
        }
      : {}),
    ...(typeof value.hero_mood === "string"
      ? { mood: value.hero_mood }
      : {}),
    ...(typeof value.tagline === "string" ? { tagline: value.tagline } : {}),
  };
}

export async function loadCityThemes(
  fetchThemes: () => Promise<unknown>,
): Promise<Record<CityName, CityTheme>> {
  try {
    const remoteThemes = await fetchThemes();
    if (!isRecord(remoteThemes)) return CITY_THEMES;

    return Object.fromEntries(
      CITY_NAMES.map((city) => [
        city,
        normalizeTheme(remoteThemes[city], CITY_THEMES[city]),
      ]),
    ) as Record<CityName, CityTheme>;
  } catch {
    return CITY_THEMES;
  }
}

export function applyCityTheme(
  city: string,
  themes: Record<CityName, CityTheme>,
): void {
  const theme = themes[city as CityName] ?? themes.Bengaluru;
  const root = document.documentElement;
  root.style.setProperty("--city-accent", theme.accent);
  root.style.setProperty("--city-accent-soft", theme.accentSoft);
  root.style.setProperty("--city-surface-tint", theme.surfaceTint);
  root.style.setProperty("--city-hero-gradient", theme.heroGradient);
  root.style.setProperty("--city-badge-ink", theme.badgeInk);
  root.style.setProperty("--city-display-font", theme.displayFont);
  root.dataset.cityMood = theme.mood;
}
