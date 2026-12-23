"use client";

import { Alert, Button, Page } from "@/components/ui";

// A page that crashed: say so and offer a retry, instead of a blank screen.
export default function ErrorPage({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <Page narrow title="This page stopped working">
      <Alert actions={<Button size="sm" onClick={reset}>Try again</Button>}>
        Your voices and audio are safe. If it happens again, look at the website log{error.digest ? ` (code ${error.digest})` : ""}.
      </Alert>
    </Page>
  );
}
