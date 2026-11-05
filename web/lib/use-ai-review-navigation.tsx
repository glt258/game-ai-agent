"use client";

import {useCallback, useEffect, useRef, useState} from "react";

type ReviewOperation = {id: number; owner: string; source: string};
export type ReviewFeedback = ReviewOperation & {state: "generating" | "ready" | "error"; message: string};

/** Navigate once to the exact result of an explicit operation, after its DOM commits. */
export function useAIReviewNavigation(owner: string) {
  const rootRef = useRef<HTMLElement | null>(null);
  const sequence = useRef(0);
  const currentOwner = useRef(owner);
  const mounted = useRef(false);
  const inFlight = useRef<ReviewOperation | null>(null);
  const [pending, setPending] = useState<{operation: ReviewOperation; key: string} | null>(null);
  const [feedback, setFeedback] = useState<ReviewFeedback | null>(null);

  useEffect(() => {
    currentOwner.current = owner;
    mounted.current = true;
    return () => {
      mounted.current = false;
      sequence.current += 1;
      inFlight.current = null;
    };
  }, [owner]);

  const isCurrent = useCallback((operation: ReviewOperation) => mounted.current
    && currentOwner.current === operation.owner && sequence.current === operation.id, []);

  const start = useCallback((source: string, message: string) => {
    // A ref closes the same-event double-click window before disabled state commits.
    if (inFlight.current) return null;
    const operation = {id: ++sequence.current, owner, source};
    inFlight.current = operation;
    setPending(null);
    setFeedback({...operation, state: "generating", message});
    return operation;
  }, [owner]);

  const complete = useCallback((operation: ReviewOperation, key?: string) => {
    if (!mounted.current) return false;
    // Background completion may update its own status, but cannot replace a
    // newer operation or navigate after the user changes context.
    setFeedback((current) => {
      if (!current || current.id !== operation.id || current.owner !== operation.owner) return current;
      const message = key ? "审核方案已就绪，请比较后决定。" : "已恢复已有建议；没有生成新方案。";
      return {...current, state: "ready", message};
    });
    if (!isCurrent(operation)) return false;
    inFlight.current = null;
    if (key) setPending({operation, key});
    return true;
  }, [isCurrent]);

  const fail = useCallback((operation: ReviewOperation, message: string) => {
    if (!mounted.current) return false;
    setFeedback((current) => {
      if (!current || current.id !== operation.id || current.owner !== operation.owner) return current;
      return {...current, state: "error", message};
    });
    if (!isCurrent(operation)) return false;
    inFlight.current = null;
    setPending(null);
    return true;
  }, [isCurrent]);

  const cancel = useCallback(() => {
    sequence.current += 1;
    inFlight.current = null;
    setPending(null);
    setFeedback(null);
  }, []);

  useEffect(() => {
    if (!pending || !isCurrent(pending.operation) || !rootRef.current) return;
    const root = rootRef.current;
    let consumed = false;
    const navigate = () => {
      if (consumed || !isCurrent(pending.operation)) return;
      const target = Array.from(root.querySelectorAll<HTMLElement>("[data-ai-review-key]"))
        .find((element) => element.dataset.aiReviewKey === pending.key && element.getClientRects().length > 0);
      if (!target) return;
      const heading = target.querySelector<HTMLElement>("[data-ai-review-heading]");
      if (!heading) return;
      consumed = true;
      observer.disconnect();
      heading.focus({preventScroll: true});
      heading.scrollIntoView({
        block: "start", inline: "nearest",
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
      });
    };
    // Conditional tabs and async restoration can commit after the success state.
    // Observe that real mount instead of guessing a delay or choosing a historic panel.
    const observer = new MutationObserver(navigate);
    observer.observe(root, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "open", "class"]});
    navigate();
    return () => observer.disconnect();
  }, [pending, isCurrent, owner]);

  return {rootRef, start, complete, fail, cancel, isCurrent, feedback: feedback?.owner === owner ? feedback : null};
}

/** Status only; the existing review panel remains the sole result UI. */
export function AIReviewFeedback({feedback, source}: {feedback: ReviewFeedback | null; source: string}) {
  if (!feedback || feedback.source !== source) return null;
  return <p className="ai-review-operation-feedback" role={feedback.state === "error" ? "alert" : "status"}
    data-ai-operation-source={source} data-state={feedback.state}>{feedback.message}</p>;
}
