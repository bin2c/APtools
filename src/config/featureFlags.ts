/**
 * Release feature flags.
 * v1.0.0 stable hides experimental beta modules (`eggs` / `survey`);
 * flip these to `true` for v1.1.1 beta builds.
 */
export const FEATURE_FLAGS = {
  enableAutoEggHunt: false,
  enableFullMapKiboSurvey: false,
} as const;
