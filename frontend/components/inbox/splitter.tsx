"use client";

import type { KeyboardEvent, PointerEvent } from "react";

import { cn } from "@/lib/utils";

const STEP = 16;

/**
 * The bar between two panes: drag it, or focus it and use the arrow keys, to resize the pane
 * before it. `size` is that pane's width (its height when `horizontal`), in pixels.
 */
export function Splitter({
  label,
  size,
  min,
  max,
  horizontal = false,
  onResize,
  className,
}: {
  label: string;
  size: number;
  min: number;
  max: number;
  horizontal?: boolean;
  onResize: (size: number) => void;
  className?: string;
}) {
  const clamp = (n: number) => Math.round(Math.min(max, Math.max(min, n)));
  const value = clamp(size);

  function drag(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    const bar = event.currentTarget;
    const start = horizontal ? event.clientY : event.clientX;
    bar.setPointerCapture(event.pointerId);
    const move = (e: globalThis.PointerEvent) => onResize(clamp(value + (horizontal ? e.clientY : e.clientX) - start));
    const stop = () => {
      bar.removeEventListener("pointermove", move);
      bar.removeEventListener("pointerup", stop);
      bar.removeEventListener("pointercancel", stop);
    };
    bar.addEventListener("pointermove", move);
    bar.addEventListener("pointerup", stop);
    bar.addEventListener("pointercancel", stop);
  }

  function key(event: KeyboardEvent<HTMLDivElement>) {
    const next =
      event.key === (horizontal ? "ArrowUp" : "ArrowLeft")
        ? value - STEP
        : event.key === (horizontal ? "ArrowDown" : "ArrowRight")
          ? value + STEP
          : event.key === "Home"
            ? min
            : event.key === "End"
              ? max
              : null;
    if (next === null) return;
    event.preventDefault(); // also keeps these keys from moving through the messages
    onResize(clamp(next));
  }

  return (
    <div
      role="separator"
      aria-label={label}
      aria-orientation={horizontal ? "horizontal" : "vertical"}
      aria-valuenow={value}
      aria-valuemin={min}
      aria-valuemax={max}
      tabIndex={0}
      onPointerDown={drag}
      onKeyDown={key}
      className={cn(
        "relative z-10 shrink-0 touch-none bg-border outline-none select-none hover:bg-primary/50 focus-visible:bg-primary",
        // A wider grip than the line it draws.
        horizontal
          ? "h-px cursor-row-resize before:absolute before:inset-x-0 before:-inset-y-1.5"
          : "w-px cursor-col-resize before:absolute before:inset-y-0 before:-inset-x-1.5",
        className,
      )}
    />
  );
}
