import { Link } from "@tanstack/react-router";
import { ComingSoon } from "../components/coming-soon";

export const Today = () => (
  <ComingSoon title="Today" milestone="M4">
    Your streak, today's focus points and the 26-week heatmap. Phase 0 sets up the engine first: AI providers, data sources and
    the path builder. Start in <Link to="/preferences/providers" className="text-accent underline">Preferences → AI providers</Link>.
  </ComingSoon>
);
export const Review = () => <ComingSoon title="Review" milestone="M4">Spaced-repetition cards from your highlights, notes and quiz misses.</ComingSoon>;
