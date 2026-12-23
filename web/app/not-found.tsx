import { Empty, LinkButton, Page } from "@/components/ui";

export default function NotFound() {
  return (
    <Page narrow title="Page not found">
      <Empty icon="search" title="There is nothing at this address">
        <LinkButton href="/" variant="primary" className="mt-4">Go to Generate</LinkButton>
      </Empty>
    </Page>
  );
}
