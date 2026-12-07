# Using the chat

PANDA answers questions about the scientific papers that use PolyAn products. It has two sources: a database that records which PolyAn products each paper used, and a full-text search over the papers and PolyAn's brochures and flyers. The chat model decides which to use; every tool call appears as a collapsible step above the answer.

## The tools

| Tool | Answers | Example question |
|---|---|---|
| `find_papers` | Which papers used products like these | "Welche Paper verwenden 3D-Epoxy-Slides?" |
| `describe_paper` | Which PolyAn products one paper used, with the quote | "Welche PolyAn-Produkte verwendet Warmt et al. (2021)?" |
| `count_papers` | How many papers, per year, journal, product line or property | "Wie viele Paper pro Jahr verwenden PolyAn-Slides?" |
| `lookup_product` | What a product number is; which catalogue products match a description, and which values they have | "Was ist das PolyAn-Produkt 104 00 201?" |
| `rag_retrieve` (full-text search) | What the papers or brochures say: methods, results, applications | "Wie wurden Streptavidin-Beads in den Papern für ELISA eingesetzt?" |

The database tools know products and papers, not what a paper used a product for. Questions about content go to the full-text search, often after `find_papers` has named the papers.

```mermaid
sequenceDiagram
    participant U as User
    participant M as Chat model
    participant D as Database tools
    participant S as Full-text search
    U->>M: question
    M->>D: find_papers, describe_paper, count_papers or lookup_product
    D-->>U: tool step: the table, "k of n" rows
    D-->>M: papers, tiers, totals, file names
    M->>S: rag_retrieve, optionally within one paper's file
    S-->>M: passages with section and page
    M-->>U: answer, sources, follow-up questions
```

## Reading a tool step

![Tool step of find_papers: the arguments, "stated: 20 of 43" and the numbered rows](images/chat-tool-step.png)

- The first block shows what the model passed to the tool, here `"product": "Epoxy-Slides"`.
- Each group heading shows how many rows the model received and how many exist: "**stated**: 20 of 43".
- Rows are numbered. The DOI links to the paper at doi.org.
- `source` says who read the paper: `rule` (pattern rules), `model` (a language model), `human` (reviewed by PolyAn in the review app).

## Tiers

`find_papers` sorts each paper into a tier, by the best mention of the requested products in it.

```mermaid
flowchart TD
    A[A paper's mention of a PolyAn product] --> B{All requested values stated?}
    B -- yes --> S[stated]
    B -- no --> C{One product named?}
    C -- yes --> D{Product has all requested values?}
    D -- yes --> F[from_product]
    D -- no --> X[not listed]
    C -- no --> E{A different value stated?}
    E -- yes --> X
    E -- no --> G{Some requested value stated?}
    G -- yes --> P[partly: possibly used]
    G -- no --> X
```

"One product named" means a printed product number, or a single catalogue product that fits everything the paper states.

| Tier | Meaning | In the answer |
|---|---|---|
| `stated` | The paper states every requested property | used |
| `from_product` | The paper names a product, and the catalogue gives that product every requested property | used; the column `not_stated` names what came from the catalogue |
| `partly` | Nothing contradicts, but the paper leaves some requested properties open | possibly used |

A search by product number has two tiers instead:

| Tier | Meaning | In the answer |
|---|---|---|
| `printed` | The paper prints this number | used |
| `possible` | The paper's product fits a group of catalogue products that contains this number; `candidate_count` is the size of the group | never "used" |

## How many rows the model sees

- Lists hold up to 20 rows by default: the papers of `find_papers`, the products of `lookup_product` per product line, the candidates when a paper reference is ambiguous.
- The tool step and the model see the same rows; the totals always count everything. The model is instructed to give both numbers when rows are left out.
- To see more, ask for them ("Zeig mir alle 43 Paper"); the model then asks the tool for more rows.
- For a description or a whole product line, `lookup_product` also lists every value of the matching products with their number of products, so "Welche Oberflächen gibt es für Slides?" is answered from the whole catalogue, not from the listed rows.

## Counting

- `count_papers` counts papers in the tiers `stated` and `from_product` (for a product number: `printed`). Papers in `partly` and `possible` are shown separately, marked "not in the counts".
- A paper counts under every value it states, so the counts per value can add up to more than the number of papers.
- When counting by a property, papers that do not state it appear separately: under `from_product` when their product has the value, otherwise as not stated.

## Sources

- Statements from the paper texts carry a token `Source N: <section> (S.<page>)`. The panel "Quellen & Belegstellen" lists these sources with the file, the page and a link to the PDF.
- Facts from the database carry no token: the tool step is their source.

## Settings

The gear in the input field opens "Einstellungen":

| Setting | Effect |
|---|---|
| Chat-Modell | The language model that answers |
| Ihre Rolle | Which documents the full-text search covers: "Gesamter Bestand", "Nur Paper" or "Nur Broschüren und Flyer". The database tools are not affected. |
| System-Prompt | The instructions the model follows. A change is saved for this user and applies to all of their chats; an empty field restores the default. |

## Asking

- Name the product line and the properties: surface, 2D or 3D, size, dye, number of wells. A product number works as printed, with or without spaces.
- Name a paper by DOI, as "Author et al. (Year)", or by title words.
- The tool reports words it did not use as a filter, and the model is instructed to name them; rephrase with catalogue wording or ask without them.
- For content across several papers, ask in two steps: first which papers, then what they report.
- The follow-up questions under "Anschlussfragen" are sent as your next question when clicked.
- Questions in German are answered in German, questions in English in English.

## What the database does not hold

- What a paper used a product for (the application); the full-text search answers this from the texts.
- Authors' institutes and countries, co-authors.
- The detection system or instrument used.
- Products of other vendors.
