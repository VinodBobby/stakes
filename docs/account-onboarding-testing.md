# Account onboarding manual test

Use Alpaca paper credentials only. Do not use live credentials or submit live
orders during this test.

1. Open Portfolio > Connected accounts > Routing and select **Add trading
   account**.
2. Select **Alpaca**, keep the environment set to **paper**, and continue to
   credentials.
3. Enter a paper API key and secret. Confirm that the values are masked and do
   not appear in browser logs or the URL.
4. Switch to another browser tab and return. Confirm the setup remains open,
   the provider and form values remain selected, and the page does not reload.
5. Save the route and select **Close and validate route**. Confirm a pending
   state appears and the setup does not close while validation is running.
6. With valid paper credentials, confirm validation succeeds, the setup shows a
   success result, and the route appears in the saved routes table as validated.
7. Repeat with invalid paper credentials. Confirm the setup stays open, shows a
   safe failure message, keeps the route recoverable, and offers retry.
8. Simulate a network failure. Confirm the setup stays open and retrying after
   the connection is restored succeeds without exposing credential material.
