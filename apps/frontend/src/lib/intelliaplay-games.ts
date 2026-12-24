/**
 * The IntelliaPlay games. They are hosted on their own site and played inside
 * the student portal's IntelliaPlay section (the paid add-on). The public
 * /intelliaplay page only shows them, with "Sign in to play".
 */
export const GAMES_ORIGIN = "https://intellia-games.vercel.app";

export interface IntelliaPlayGame {
  slug: string;
  name: string;
  topic: string;
  blurb: string;
}

export const INTELLIAPLAY_GAMES: IntelliaPlayGame[] = [
  { slug: "clock-station", name: "Clock Station", topic: "Time & Clocks", blurb: "Explore time and challenge your clock-reading skills." },
  { slug: "math-runner", name: "Math Runner", topic: "Mental Math", blurb: "Run, react, and solve mathematical challenges along the way." },
  { slug: "tug-of-war", name: "Tug of War", topic: "Math Battle", blurb: "Put your maths skills to the test in a two-player tug-of-war." },
  { slug: "golf-challenge", name: "Golf Challenge", topic: "Physics & Curves", blurb: "Aim carefully, make your move, and take on a fun golf challenge." },
  { slug: "vector-skies", name: "Vector Skies", topic: "3D Vectors", blurb: "Explore a world of movement, direction, and exciting challenges." },
  { slug: "math-merge", name: "MathMerge", topic: "Number Puzzle", blurb: "Slide and merge number tiles to discover powers of two." },
  { slug: "times-table-tower", name: "Times Table Tower", topic: "Times Tables", blurb: "Climb 100 levels of addition, multiplication, division and fractions." },
  { slug: "pizza-fraction-slicer", name: "Pizza Fraction Adventure", topic: "Fractions", blurb: "Slice, shade and serve pizzas while mastering fractions." },
  { slug: "catch-the-correct-answer", name: "Catch the Correct Answer", topic: "Speed Math", blurb: "A retro arcade game where falling numbers test your reflexes." },
  { slug: "math-buggy-rush", name: "Math Buggy Rush", topic: "Kart Racing", blurb: "Steer your buggy through arithmetic gates to overtake and win." },
];

export const gameImage = (slug: string) => `${GAMES_ORIGIN}/assets/games/${slug}.jpg`;
export const gameUrl = (slug: string) => `${GAMES_ORIGIN}/games/${slug}`;
export const findGame = (slug: string | null) => INTELLIAPLAY_GAMES.find((g) => g.slug === slug) ?? null;
