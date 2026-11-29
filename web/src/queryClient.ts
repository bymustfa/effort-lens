import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "@/api/client";

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        // A 4xx will not fix itself; retry only network and server errors.
        retry: (count, error) =>
          !(error instanceof ApiError && error.status < 500) && count < 2,
      },
    },
  });
}

/** Pages that show live state poll at this interval (no SSE in this version). */
export const LIVE_REFETCH_MS = 30_000;
