// A compile-time check, no code at run time: the hand-written types of ./api.ts against the generated
// ../api/schema.d.ts (API 1.5.0). Every answer of the server must fit the type the app reads it with, and every
// value the app sends must be one the server takes. When the contract moves, `tsc` fails here first.
import type { components, operations } from "../api/schema";
import type * as A from "./api";

type S = components["schemas"];
type Fits<Server, Client> = [Server] extends [Client] ? true : { server: Server; client: Client };
type Same<X, Y> = [X] extends [Y] ? ([Y] extends [X] ? true : { x: X; y: Y }) : { x: X; y: Y };
type Ok<T extends true> = T;
// Coordinates come as number[] in the schema and are read as pairs and boxes here: those fields are left out of
// the field-by-field check and their names are checked instead.
type Less<T, K extends keyof T> = Omit<T, K>;

export type Answers = [
  Ok<Fits<S["AssessorMeta"]["before"], A.Flight>>,
  Ok<Fits<Less<S["AssessorTown"], "bbox">, Less<A.Town, "bbox">>>,
  Ok<Fits<S["AssessorKind"], A.KindCount>>,
  Ok<Fits<Less<S["AssessorMeta"], "towns">, Less<A.Meta, "towns">>>,
  Ok<Fits<S["AssessorSuggestion"], A.Suggestion>>,
  Ok<Fits<S["AssessorReview"], A.Review>>,
  Ok<Fits<S["AssessorCard"], A.Card>>,
  Ok<Fits<S["AssessorAt"]["items"], A.Card[]>>,
  Ok<Fits<S["AssessorList"], A.List>>,
  Ok<Fits<S["AssessorFilters"], A.ReadFilters>>,
  Ok<Fits<S["AssessorSearch"], A.SearchResult>>,
  Ok<Fits<Less<S["AssessorView"], "outline">, Less<A.PhotoView, "outline">>>,
  Ok<Fits<Less<S["AssessorFinding"], "shape">, Less<A.Finding, "shape">>>,
  Ok<Fits<S["AssessorRecord"], A.TownRecord>>,
  Ok<Fits<S["AssessorChecked"], A.Property["checked"]>>,
  Ok<Fits<S["AssessorAiCheck"], A.AiCheck>>,
  Ok<
    Fits<
      Less<S["AssessorProperty"], "bbox" | "geometry" | "views" | "findings">,
      Less<A.Property, "bbox" | "geometry" | "views" | "findings">
    >
  >,
  Ok<Fits<S["AssessorPointProps"], A.ChangePoint>>,
  // the same field names on both sides, so a renamed or new field is seen
  Ok<Same<keyof S["AssessorCard"], keyof A.Card>>,
  Ok<Same<keyof S["AssessorProperty"], keyof A.Property>>,
  Ok<Same<keyof S["AssessorView"], keyof A.PhotoView>>,
  Ok<Same<keyof S["AssessorFinding"], keyof A.Finding>>,
  Ok<Same<keyof S["AssessorRecord"], keyof A.TownRecord>>,
  Ok<Same<keyof S["AssessorTown"], keyof A.Town>>,
  Ok<Same<keyof S["AssessorMeta"], keyof A.Meta>>,
  Ok<Same<keyof S["AssessorSearch"], keyof A.SearchResult>>,
  Ok<Same<keyof S["AssessorFilters"], keyof A.Filters>>,
];

type ListQuery = NonNullable<operations["listAssessorChanges"]["parameters"]["query"]>;
type FilterQuery = ReturnType<typeof A.filterQuery>;
export type Requests = [
  Ok<Same<NonNullable<ListQuery["review"]>, A.ReviewFilter>>,
  Ok<Same<NonNullable<ListQuery["sort"]>, A.Sort>>,
  Ok<Same<NonNullable<ListQuery["level"]>, NonNullable<A.Filters["level"]>>>,
  // every filter the app sends is a parameter of the list, the points and the CSV file
  Ok<Fits<keyof FilterQuery, keyof ListQuery>>,
  Ok<Fits<keyof FilterQuery, keyof NonNullable<operations["getAssessorChangePoints"]["parameters"]["query"]>>>,
  Ok<Fits<keyof FilterQuery, keyof NonNullable<operations["getAssessorChangesCsv"]["parameters"]["query"]>>>,
  Ok<Fits<{ status: A.ReviewStatus | null; note: string }, S["AssessorReviewPut"]>>,
  // the review PUT and the AI check POST must carry the client header
  Ok<Fits<"X-Earthgrep-Client", keyof operations["postAssessorAiCheck"]["parameters"]["header"]>>,
  Ok<Fits<"X-Earthgrep-Client", keyof operations["putAssessorReview"]["parameters"]["header"]>>,
  Ok<Fits<"q", keyof NonNullable<operations["searchAssessorChanges"]["parameters"]["query"]>>>,
  Ok<Same<keyof operations["getAssessorAt"]["parameters"]["query"], "lon" | "lat">>,
];
