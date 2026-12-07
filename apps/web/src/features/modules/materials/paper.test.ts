import { leftOutText, paperChip, parseTotal, parseYear } from "./paper";

test("the chip names the sitting and year, and needs both", () => {
  expect(paperChip({ year: 2017, sitting: "test_1" })).toBe("Test 1 · 2017");
  expect(paperChip({ year: 2024, sitting: "exam" })).toBe("Exam · 2024");
  expect(paperChip({ year: null, sitting: "exam" })).toBeNull();
  expect(paperChip({ year: 2017, sitting: null })).toBeNull();
});

test("left-out pages are counted in words", () => {
  expect(leftOutText(0)).toBe("No pages left out");
  expect(leftOutText(1)).toBe("1 page left out");
  expect(leftOutText(3)).toBe("3 pages left out");
});

test("a year is empty or between 1990 and 2100", () => {
  expect(parseYear("")).toEqual({ value: null });
  expect(parseYear(" 2017 ")).toEqual({ value: 2017 });
  expect(parseYear("1989")).toHaveProperty("error");
  expect(parseYear("2101")).toHaveProperty("error");
  expect(parseYear("20.5")).toHaveProperty("error");
});

test("a printed total is positive with at most one decimal", () => {
  expect(parseTotal("")).toEqual({ value: null });
  expect(parseTotal("50")).toEqual({ value: 50 });
  expect(parseTotal("37.5")).toEqual({ value: 37.5 });
  expect(parseTotal("0")).toHaveProperty("error");
  expect(parseTotal("12.25")).toHaveProperty("error");
  expect(parseTotal("-3")).toHaveProperty("error");
});
