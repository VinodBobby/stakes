import { API_CONTRACT_VERSION } from "@stakes/contracts";

const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ??
  "http://127.0.0.1:8000";

type PreferenceChange = {
  list_id: string;
  subscribed: boolean;
};

export type PublicSubscriptionPreferences = {
  email: string;
  lists: Array<{
    list_id: string;
    list_name: string;
    list_description: string | null;
    subscribed: boolean;
  }>;
};

export type MemberSubscription = {
  list_id: string;
  key: string;
  name: string;
  description: string | null;
  kind: "system" | "custom";
  category: "trading_activity" | "strategy_alerts" | "product" | "marketing";
  subscribed: boolean;
};

export class NotificationRequestError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "NotificationRequestError";
  }
}

async function notificationRequest<T>(
  path: string,
  options: {
    body?: unknown;
    method?: "GET" | "POST" | "PUT";
    token?: string | null;
  } = {},
): Promise<T> {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    method: options.method ?? "GET",
    headers: {
      Accept: "application/json",
      "X-Stakes-Contract-Version": String(API_CONTRACT_VERSION),
      ...(options.body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
    },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });

  if (response.headers.get("x-stakes-contract-version") !== String(API_CONTRACT_VERSION)) {
    throw new NotificationRequestError("The API returned an unsupported contract version.");
  }

  if (!response.ok) {
    throw new NotificationRequestError(await responseMessage(response));
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

async function responseMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as {
      detail?: { message?: string } | string;
      error?: { message?: string };
    };
    if (typeof body.error?.message === "string") {
      return body.error.message;
    }
    if (typeof body.detail === "string") {
      return body.detail;
    }
    if (typeof body.detail?.message === "string") {
      return body.detail.message;
    }
  } catch {
    // Use the status below when the response does not contain JSON.
  }
  return `Request failed (${response.status}).`;
}

function queryToken(token: string): string {
  return `?token=${encodeURIComponent(token)}`;
}

export function subscribeToPublicList(
  payload: {
    public_id: string;
    email: string;
    first_name: string | null;
    country_code: string | null;
    consent_text_version: string;
    turnstile_token: string;
  },
) {
  return notificationRequest<{ status: "check_your_inbox" }>(
    "/subscriptions/subscribe",
    { method: "POST", body: payload },
  );
}

export function confirmPublicSubscription(token: string) {
  return notificationRequest<{
    status: "confirmed" | "already_confirmed";
    list_name: string;
  }>(`/subscriptions/confirm${queryToken(token)}`, { method: "POST" });
}

export function previewPublicUnsubscribe(token: string) {
  return notificationRequest<{
    list_name: string;
    list_description: string | null;
    currently_subscribed: boolean;
  }>(`/subscriptions/unsubscribe/preview${queryToken(token)}`);
}

export function unsubscribePublicSubscription(token: string) {
  return notificationRequest<{ list_name: string; undo_token: string }>(
    `/subscriptions/unsubscribe${queryToken(token)}`,
    { method: "POST" },
  );
}

export function resubscribePublicSubscription(token: string) {
  return notificationRequest<{
    status: "confirmed" | "already_confirmed";
    list_name: string;
  }>(`/subscriptions/resubscribe${queryToken(token)}`, { method: "POST" });
}

export function readPublicPreferences(token: string) {
  return notificationRequest<PublicSubscriptionPreferences>(
    `/subscriptions/preferences${queryToken(token)}`,
  );
}

export function updatePublicPreferences(
  token: string,
  changes: PreferenceChange[],
  unsubscribeAll = false,
) {
  return notificationRequest<PublicSubscriptionPreferences>(
    `/subscriptions/preferences${queryToken(token)}`,
    {
      method: "POST",
      body: { changes, unsubscribe_all: unsubscribeAll },
    },
  );
}

export function recordUnsubscribeReason(token: string, reason: string) {
  return notificationRequest<void>(
    `/subscriptions/unsubscribe/reason${queryToken(token)}`,
    { method: "POST", body: { reason } },
  );
}

export function readMemberSubscriptions(accountId: string, token: string) {
  return notificationRequest<MemberSubscription[]>(
    `/me/subscriptions?platform_account_id=${encodeURIComponent(accountId)}`,
    { token },
  );
}

export function updateMemberSubscriptions(
  accountId: string,
  changes: PreferenceChange[],
  token: string,
) {
  return notificationRequest<MemberSubscription[]>(
    `/me/subscriptions?platform_account_id=${encodeURIComponent(accountId)}`,
    { method: "PUT", token, body: { changes } },
  );
}

export { apiBaseUrl };
