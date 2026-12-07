import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, API_URL } from "@/lib/api/client";
import { unwrap } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";

import type { MaterialKind } from "./kinds";
import type { Sitting } from "./paper";

export type Material = components["schemas"]["MaterialOut"];
export type MaterialChanges = components["schemas"]["MaterialUpdate"];

/** A past paper's details at upload (sent only for kind past_paper). */
export type NewPaper = { year: number | null; sitting: Sitting | null; ownSubmission: boolean };

export type NewMaterial = {
  file: File;
  kind: MaterialKind;
  title: string;
  allowAi: boolean;
  paper?: NewPaper;
};

/** How often the list refreshes while something is still being processed. */
export const POLL_MS = 2000;

export const materialKeys = {
  list: (moduleId: string) => ["materials", moduleId] as const,
};

const inFlight = (m: Material) => m.status === "uploaded" || m.status === "processing";

/** The module's materials, refreshed every 2 s while any is waiting or processing. */
export function useMaterials(moduleId: string) {
  return useQuery({
    queryKey: materialKeys.list(moduleId),
    queryFn: () =>
      unwrap(
        api.GET("/modules/{module_id}/materials", { params: { path: { module_id: moduleId } } }),
      ),
    refetchInterval: (query) => (query.state.data?.some(inFlight) ? POLL_MS : false),
  });
}

/** One material; `enabled` false when the caller already has what it needs. */
export function useMaterial(materialId: string, enabled = true) {
  return useQuery({
    queryKey: ["materials", "one", materialId],
    enabled,
    queryFn: () =>
      unwrap(
        api.GET("/materials/{material_id}", { params: { path: { material_id: materialId } } }),
      ),
  });
}

/** The stored original, as the viewer loads it (same origin, so the session goes along). */
export const materialFileUrl = (materialId: string) => `${API_URL}/materials/${materialId}/file`;

export function useUploadMaterial(moduleId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ file, kind, title, allowAi, paper }: NewMaterial) => {
      // The API refuses past-paper fields on any other kind.
      const details = kind === "past_paper" ? paper : undefined;
      return unwrap(
        api.POST("/modules/{module_id}/materials", {
          params: { path: { module_id: moduleId } },
          // OpenAPI types a binary field as a string; the File goes into the form below.
          body: {
            file: file.name,
            kind,
            title: title.trim() || null,
            allow_ai: details?.ownSubmission ? false : allowAi,
            year: details?.year ?? null,
            sitting: details?.sitting ?? null,
            own_submission: details ? details.ownSubmission : null,
          },
          bodySerializer: (body) => {
            const form = new FormData();
            form.append("file", file, file.name);
            form.append("kind", body.kind);
            if (body.title) form.append("title", body.title);
            form.append("allow_ai", String(body.allow_ai));
            if (body.year != null) form.append("year", String(body.year));
            if (body.sitting) form.append("sitting", body.sitting);
            if (body.own_submission != null) {
              form.append("own_submission", String(body.own_submission));
            }
            return form;
          },
        }),
      );
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: materialKeys.list(moduleId) }),
  });
}

function useMaterialMutation<TArgs>(
  moduleId: string,
  mutationFn: (args: TArgs) => Promise<unknown>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: materialKeys.list(moduleId) }),
        // A change of kind adds or removes a past paper's details.
        queryClient.invalidateQueries({ queryKey: ["materials", "paper"] }),
      ]),
  });
}

export function useUpdateMaterial(moduleId: string) {
  return useMaterialMutation(
    moduleId,
    ({ id, changes }: { id: string; changes: MaterialChanges }) =>
      unwrap(
        api.PATCH("/materials/{material_id}", {
          params: { path: { material_id: id } },
          body: changes,
        }),
      ),
  );
}

export function useDeleteMaterial(moduleId: string) {
  return useMaterialMutation(moduleId, (id: string) =>
    unwrap(api.DELETE("/materials/{material_id}", { params: { path: { material_id: id } } })),
  );
}

export function useRetryMaterial(moduleId: string) {
  return useMaterialMutation(moduleId, (id: string) =>
    unwrap(api.POST("/materials/{material_id}/retry", { params: { path: { material_id: id } } })),
  );
}

// --- Past papers (ADR 0033) ------------------------------------------------------------

export type PastPaper = components["schemas"]["PastPaperOut"];
export type PastPaperChanges = components["schemas"]["PastPaperUpdate"];

const paperKey = (materialId: string) => ["materials", "paper", materialId] as const;

/** A past paper's details; `enabled` false for any other kind. */
export function usePaper(materialId: string, enabled = true) {
  return useQuery({
    queryKey: paperKey(materialId),
    enabled,
    queryFn: () =>
      unwrap(
        api.GET("/materials/{material_id}/paper", {
          params: { path: { material_id: materialId } },
        }),
      ),
  });
}

export function useUpdatePaper(moduleId: string, materialId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (changes: PastPaperChanges) =>
      unwrap(
        api.PATCH("/materials/{material_id}/paper", {
          params: { path: { material_id: materialId } },
          body: changes,
        }),
      ),
    onSuccess: (paper) => queryClient.setQueryData(paperKey(materialId), paper),
    onSettled: () => queryClient.invalidateQueries({ queryKey: materialKeys.list(moduleId) }),
  });
}

export type PageSummary = components["schemas"]["PageSummary"];
export type Page = components["schemas"]["PageOut"];

/** A material's extracted pages, without their text. */
export function usePages(materialId: string) {
  return useQuery({
    queryKey: ["materials", "pages", materialId],
    queryFn: () =>
      unwrap(
        api.GET("/materials/{material_id}/pages", {
          params: { path: { material_id: materialId } },
        }),
      ),
  });
}

/** One page's extracted text. */
export function usePage(materialId: string, pageNumber: number | null) {
  return useQuery({
    queryKey: ["materials", "pages", materialId, pageNumber],
    enabled: pageNumber !== null,
    queryFn: () =>
      unwrap(
        api.GET("/materials/{material_id}/pages/{page_number}", {
          params: { path: { material_id: materialId, page_number: pageNumber ?? 1 } },
        }),
      ),
  });
}

export type SearchResults = components["schemas"]["SearchOut"];
export type SearchResult = components["schemas"]["SearchResult"];

/** Hybrid search over the module's indexed materials. Idle until there's a query. */
export function useSearch(moduleId: string, query: string) {
  const q = query.trim();
  return useQuery({
    // Under the materials list key, so uploads, edits and deletes refresh it too.
    queryKey: [...materialKeys.list(moduleId), "search", q] as const,
    enabled: q.length > 0,
    queryFn: () =>
      unwrap(
        api.GET("/modules/{module_id}/search", {
          params: { path: { module_id: moduleId }, query: { q } },
        }),
      ),
  });
}

// --- Topics found per material (decisions 0006, 0007) ------------------------------

export type MaterialTopicState = components["schemas"]["MaterialTopicStatus"];

const topicStateKey = (moduleId: string) => ["materials", "topics", moduleId] as const;

/** Each eligible material's topic state; refreshed every few seconds while `poll`. */
export function useMaterialTopicStates(moduleId: string, poll: boolean) {
  return useQuery({
    queryKey: topicStateKey(moduleId),
    queryFn: () =>
      unwrap(
        api.GET("/modules/{module_id}/topic-map/materials", {
          params: { path: { module_id: moduleId } },
        }),
      ),
    refetchInterval: poll ? POLL_MS * 2 : false,
  });
}

export function useRetryMaterialTopics(moduleId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (materialId: string) =>
      unwrap(
        api.POST("/materials/{material_id}/topics/retry", {
          params: { path: { material_id: materialId } },
        }),
      ),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: topicStateKey(moduleId) }),
        queryClient.invalidateQueries({ queryKey: ["topic-map", moduleId] }),
      ]),
  });
}
