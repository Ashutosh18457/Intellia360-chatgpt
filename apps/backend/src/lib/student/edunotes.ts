/**
 * edunotes.ts
 *
 * Centralized server-side EduNotes registry for mapping lesson IDs
 * to Google Drive files per grade.
 */

import fs from "fs";
import path from "path";

export interface EduNotesItem {
  lessonId: string;
  fileId: string | null;
  fileName: string;
  previewUrl: string;
}

export interface EduNotesConfig {
  fileId?: string;
  localFile?: string;
  fileName: string;
}

/**
 * Registry of EduNotes Google Drive file IDs keyed by grade and lessonId.
 *
 * IMPORTANT:
 * lessonId must exactly match the lessonId used in curriculum.json.
 */
export const EDUNOTES_REGISTRY: Record<
  string,
  Record<string, EduNotesConfig>
> = {
  // ============================================================
  // GRADE 1
  // ============================================================
  grade1: {
    // 1. Counting Numbers up to 100
    "counting-numbers-up-to-100": {
      fileId: "10nQ9gQodtc3CBO1rPclGIoEkoVNFPsK_",
      fileName: "Counting numbers up to 100.pdf",
    },

    // 2. Reading and Writing Numbers
    "reading-writing-numbers": {
      fileId: "19XytCZzrIiKjGio-A6x5QDt9XR3DjF_U",
      fileName: "Reading and Writing Numbers.pdf",
    },

    // 3. Place Value (Tens and Ones)
    "place-value-tens-and-ones": {
      fileId: "1kfart5O9nVWqlr73GaW1uqeupC01TcsD",
      fileName: "Place Value (Tens and Ones).pdf",
    },

    // 4. Comparing and Ordering Numbers
    "comparing-and-ordering-numbers": {
      fileId: "15P4E-E4e5Zmg0i3vXv9O9V1krKDJQIQK",
      fileName: "Comparing and Ordering Numbers.pdf",
    },

    // 5. Number Patterns
    "number-patterns": {
      fileId: "1HxAvWjbVDDw2Jm_1mpKDyKXsbdl0FBJU",
      fileName: "Number Patterns.pdf",
    },

    // 6. Ordinal Numbers
    "ordinal-numbers": {
      fileId: "1WTLNo1jwpxzo8HtHbP5RJXmNBL38CnMg",
      fileName: "Ordinal Numbers.pdf",
    },

    // 7. Numbers and Counting Test Series
    // Add its Google Drive ID when available.
  },

  // ============================================================
  // GRADE 2
  // ============================================================
  grade2: {
    // Add Grade 2 EduNotes here when available.
  },

  // ============================================================
  // GRADE 5
  // ============================================================
  grade5: {
    "numbers-up-to-10000000": {
      localFile: "Numbers up to 10,000,000.pdf",
      fileName: "Numbers up to 10,000,000.pdf",
    },
    "place-value": {
      localFile: "place number.pdf",
      fileName: "Place value.pdf",
    },
    "reading-and-writing-large-numbers": {
      localFile: "read and write large numbers..pdf",
      fileName: "Reading and writing large numbers.pdf",
    },
    "comparing-and-ordering-numbers": {
      localFile: "comparing and ordering numbers.pdf",
      fileName: "Comparing and ordering numbers.pdf",
    },
    "rounding-numbers": {
      localFile: "Rounding numbers.pdf",
      fileName: "Rounding numbers.pdf",
    },
    "number-patterns": {
      localFile: "Number_Pattern_Blueprint.pdf",
      fileName: "Number patterns.pdf",
    },
    "understanding-fractions": {
      localFile: "understaing fraction.pdf",
      fileName: "Understanding fractions.pdf",
    },
    "fraction-as-division": {
      localFile: "Fractions_as_Division.pdf",
      fileName: "Fraction as division.pdf",
    },
    "equivalent-fractions": {
      localFile: "equalenti_Fractions.pdf",
      fileName: "Equivalent fractions.pdf",
    },
    "improper-fractions": {
      localFile: "Improper fractions.pdf",
      fileName: "Improper fractions.pdf",
    },
    "mixed-numbers": {
      localFile: "Mixed number.pdf",
      fileName: "Mixed numbers.pdf",
    },
    "place-value-up-to-three-decimal-places": {
      localFile: "Place value up to three decimal places.pdf",
      fileName: "Place value up to three decimal places.pdf",
    },
    "comparing-decimals": {
      localFile: "Comparing decimals.pdf",
      fileName: "Comparing decimals.pdf",
    },
    "ordering-decimals": {
      localFile: "orderingDecimal_.pdf",
      fileName: "Ordering decimals.pdf",
    },
    "rounding-decimals": {
      localFile: "Rounding decimals.pdf",
      fileName: "Rounding decimals.pdf",
    },
    "understanding-percentages": {
      localFile: "Understanding percentages.pdf",
      fileName: "Understanding percentages.pdf",
    },
    "percentage-as-per-hundred": {
      localFile: "Percentage as “per hundred”.pdf",
      fileName: "Percentage as per hundred.pdf",
    },
    "convert-fraction-percentage": {
      localFile: "convert Fraction to percentage.pdf",
      fileName: "Convert Fraction to Percentage.pdf",
    },
    "convert-decimal-percentage": {
      localFile: "Convert Decimal ↔ Percentage.pdf",
      fileName: "Convert Decimal to Percentage.pdf",
    },
    "understanding-ratio": {
      localFile: "Understanding ratio.pdf",
      fileName: "Understanding ratio.pdf",
    },
    "ratio-notation": {
      localFile: "Ratio notation.pdf",
      fileName: "Ratio notation.pdf",
    },
    "simplifying-ratios": {
      localFile: "Simplifying ratios.pdf",
      fileName: "Simplifying ratios.pdf",
    },
    "equivalent-ratios": {
      localFile: "Equivalent ratios.pdf",
      fileName: "Equivalent ratios.pdf",
    },
    "length-metric-conversions": {
      localFile: "Length Metric conversions.pdf",
      fileName: "Length metric conversions.pdf",
    },
    "mass-metric-conversions": {
      localFile: "Mass Metric conversions.pdf",
      fileName: "Mass metric conversions.pdf",
    },
    "cubic-units": {
      localFile: "Volume_Blueprint.pdf",
      fileName: "Cubic units.pdf",
    },
    "cubes": {
      localFile: "The_Architecture_of_Cubes.pdf",
      fileName: "Cubes.pdf",
    },
    "cuboids": {
      localFile: "Cuboids.pdf",
      fileName: "Cuboids.pdf",
    },
    "volume-formula": {
      localFile: "Volume_ formula(1).pdf",
      fileName: "Volume formula.pdf",
    },
    "word-problems": {
      localFile: "Word problems.pdf",
      fileName: "Word problems.pdf",
    },
    "time-intervals": {
      localFile: "Time intervals.pdf",
      fileName: "Time intervals.pdf",
    },
    "timetables": {
      localFile: "Timetables.pdf",
      fileName: "Timetables.pdf",
    },
    "elapsed-time": {
      localFile: "Elapsed time.pdf",
      fileName: "Elapsed time.pdf",
    },
    "simple-rate-problems": {
      localFile: "Simple rate problems.pdf",
      fileName: "Simple rate problems.pdf",
    },
    "area-of-rectangles": {
      localFile: "Area of rectangles.pdf",
      fileName: "Area of rectangles.pdf",
    },
    "area-of-squares": {
      localFile: "Area of squares.pdf",
      fileName: "Area of squares.pdf",
    },
    "area-of-triangles": {
      localFile: "Area of triangles.pdf",
      fileName: "Area of triangles.pdf",
    },
    "composite-figures": {
      localFile: "Composite figures.pdf",
      fileName: "Composite figures.pdf",
    },
    "types-of-angles": {
      localFile: "Types of angles.pdf",
      fileName: "Types of angles.pdf",
    },
    "angles-on-a-straight-line": {
      localFile: "angle on _Straight_Line_Angles.pdf",
      fileName: "Angles on a straight line.pdf",
    },
    "angles-around-a-point": {
      localFile: "Angles_Around_a_Point.pdf",
      fileName: "Angles around a point.pdf",
    },
    "types-of-triangles": {
      localFile: "Types of triangles.pdf",
      fileName: "Types of triangles.pdf",
    },
    "interior-angles": {
      localFile: "Interior angles.pdf",
      fileName: "Interior angles.pdf",
    },
    "triangle-properties": {
      localFile: "triangles Properties.pdf",
      fileName: "Triangle properties.pdf",
    },
    "trapezium": {
      localFile: "Trapezium.pdf",
      fileName: "Trapezium.pdf",
    },
    "parallelogram": {
      localFile: "Parallelogram.pdf",
      fileName: "Parallelogram.pdf",
    },
    "square": {
      localFile: "Square.pdf",
      fileName: "Square.pdf",
    },
    "rectangle": {
      localFile: "Rectangle.pdf",
      fileName: "Rectangle.pdf",
    },
    "rhombus": {
      localFile: "Rhombus.pdf",
      fileName: "Rhombus.pdf",
    },
    "lines-of-symmetry": {
      localFile: "Lines of symmetry.pdf",
      fileName: "Lines of symmetry.pdf",
    },
    "line-graphs": {
      localFile: "Mastering_Line_Graphs.pdf",
      fileName: "Line graphs.pdf",
    },
    "reading-tables": {
      localFile: "Reading tables.pdf",
      fileName: "Reading tables.pdf",
    },
    "bar-graphs": {
      localFile: "Bar graphs.pdf",
      fileName: "Bar graphs.pdf",
    },
    "interpreting-data": {
      localFile: "Interpreting data.pdf",
      fileName: "Interpreting data.pdf",
    },
    "pie-charts-basic-interpretation": {
      localFile: "Pie charts (basic interpretation).pdf",
      fileName: "Pie charts (basic interpretation).pdf",
    },
    "collecting-data": {
      localFile: "Collecting data.pdf",
      fileName: "Collecting data.pdf",
    },
  },
};

/**
 * Resolves a local EduNotes PDF path when a grade/lesson entry is backed by
 * a local file instead of Google Drive.
 */
export function resolveLocalEduNotePath(
  grade: string,
  lessonId: string
): { filePath: string; fileName: string } | null {
  if (!grade || !lessonId) return null;
  const normalizedGrade = grade.toLowerCase();
  if (!/^grade([1-9]|1[0-2])$/.test(normalizedGrade)) return null;

  const noteConfig = EDUNOTES_REGISTRY[normalizedGrade]?.[lessonId];
  if (!noteConfig?.localFile) return null;

  const safeName = path.basename(noteConfig.localFile);
  if (safeName !== noteConfig.localFile) return null;

  const baseDir = path.resolve(
    process.cwd(),
    "../../services/ai-tutor/knowledge_base/documents",
    normalizedGrade,
    "mathematics"
  );
  const filePath = path.join(baseDir, safeName);
  if (!fs.existsSync(filePath)) return null;

  return { filePath, fileName: noteConfig.fileName };
}

/**
 * Returns EduNotes item for a given lessonId and grade.
 *
 * Dynamically builds the Google Drive preview URL from the
 * stored fileId, or points to the local content endpoint.
 */
export function getEduNotes(
  lessonId: string,
  grade: string = "grade1"
): EduNotesItem | null {
  if (!lessonId) {
    return null;
  }

  const normalizedGrade = grade.toLowerCase();

  const gradeData = EDUNOTES_REGISTRY[normalizedGrade];

  if (!gradeData) {
    return null;
  }

  const noteConfig = gradeData[lessonId];

  if (!noteConfig || (!noteConfig.fileId && !noteConfig.localFile)) {
    return null;
  }

  if (noteConfig.fileId) {
    return {
      lessonId,
      fileId: noteConfig.fileId,
      fileName: noteConfig.fileName,
      previewUrl: `https://drive.google.com/file/d/${noteConfig.fileId}/preview`,
    };
  }

  return {
    lessonId,
    fileId: null,
    fileName: noteConfig.fileName,
    previewUrl: `/api/student/edunotes/content?lessonId=${encodeURIComponent(lessonId)}&grade=${encodeURIComponent(normalizedGrade)}`,
  };
}