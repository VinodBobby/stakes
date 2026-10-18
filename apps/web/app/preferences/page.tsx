import { PreferencesScreen } from "../../features/notifications/subscriptionScreens";

export default async function PreferencesPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token = "" } = await searchParams;
  return <PreferencesScreen token={token} />;
}
