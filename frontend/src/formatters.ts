const LABEL_WORDS: Record<string, string> = {
  api: "API",
  eta: "ETA",
  jain: "Jain",
  nonveg: "Non-Veg",
  veg: "Veg",
};

export function formatLabel(value: string): string {
  return value
    .replace(/[_-]+/g, " ")
    .trim()
    .split(/\s+/)
    .map((word) => {
      const lower = word.toLocaleLowerCase();
      return LABEL_WORDS[lower] ?? lower.charAt(0).toLocaleUpperCase() + lower.slice(1);
    })
    .join(" ");
}
