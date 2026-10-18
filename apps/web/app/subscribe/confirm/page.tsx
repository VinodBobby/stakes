import { ConfirmSubscriptionScreen } from "../../../features/notifications/subscriptionScreens";

export default async function ConfirmSubscriptionPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token = "" } = await searchParams;
  return <ConfirmSubscriptionScreen token={token} />;
}
