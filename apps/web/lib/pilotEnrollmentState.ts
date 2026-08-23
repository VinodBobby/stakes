import type { PilotEnrollment } from "@stakes/contracts";

export type PilotEnrollmentLoadState = {
  rows: PilotEnrollment[];
  error: string;
};

export function pilotEnrollmentLoadSucceeded(
  rows: PilotEnrollment[],
): PilotEnrollmentLoadState {
  return { rows, error: "" };
}

export function pilotEnrollmentLoadFailed(
  error: unknown,
): PilotEnrollmentLoadState {
  return {
    rows: [],
    error:
      error instanceof Error
        ? error.message
        : "Pilot enrollment state is unavailable.",
  };
}
