export type AiTutorApplicationStatus =
  | "success"
  | "insufficient_context"
  | "knowledge_base_empty"
  | "safety_refusal"
  | "conversational_response"
  | "invalid_model_output"
  | "grounding_failed"
  | "provider_not_configured"
  | "retrieval_error"
  | "generation_error"
  | "request_timeout"
  | "service_overloaded"
  | "invalid_query";

export interface AiTutorCitation {
  citationId: string;
  grade: number;
  documentTitle: string;
  subject: string;
  chapter: string;
  lessonTitle: string;
  topic: string;
  lessonNumber: number | null;
  pageNumber: number;
  pageRange: string | null;
}

export interface AiTutorRequest {
  message: string;
  grade: string;
  conversationId?: string;
  lessonId?: string;
  lessonTitle?: string;
  topic?: string;
  conversationHistory?: Array<{ sender: "bot" | "user"; text: string }>;
}

export interface AiTutorDiagram {
  kind: string;
  title: string;
  svg: string;
  caption?: string | null;
}

export interface AiTutorResponse {
  success: boolean;
  answer: string;
  grade?: string;
  conversationId?: string;
  lessonId?: string;
  accessAllowed?: boolean;
  requiresPurchase?: boolean;
  /** Today's AI Tutor questions against the membership's daily limit (null: no limit). */
  quota?: { used: number; limit: number | null };
  status?: AiTutorApplicationStatus;
  requestId?: string;
  citations?: AiTutorCitation[];
  diagram?: AiTutorDiagram | null;
}
