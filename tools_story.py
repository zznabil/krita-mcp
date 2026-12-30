"""MCP tool definitions for the story operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    number = {"type": "number"}
    integer = {"type": "integer"}
    string = {"type": "string"}
    boolean = {"type": "boolean"}
    when = {"type": ["string", "number"],
            "description": "YYYY, YYYY-MM, YYYY-MM-DD, or a plain number."}

    def objects(required=None, **properties):
        return {"type": "array", "items": {
            "type": "object", "properties": properties,
            "required": required or [], "additionalProperties": False}}

    def one_of(*values):
        return {"type": "string", "enum": list(values)}

    def described(schema, text):
        return dict(schema, description=text)

    name = described(string, "Name of the new document; must not be open already.")
    preview = described(boolean, "Return a picture of the result; default true.")

    return [
        tool("storyboard_sheet",
             "Make storyboard page(s) as new documents: a grid of frames with "
             "shot number, shot type, action and dialogue notes, duration and "
             "running total. Extra frames go to more pages (name-p1, name-p2). "
             "Notes that do not fit are cut and listed in truncated_shots. "
             "Text is editable; each page has an empty Sketch layer.",
             {"frames": objects(
                 image=described(string, "Picture file for the frame."),
                 shot=described(string, "Shot number; default 1, 2, 3..."),
                 type=described(string, "e.g. WIDE, CU, OTS."),
                 action=string, dialogue=string,
                 duration=described(number, "Seconds, 0 or more.")),
              "name": name, "title": string,
              "columns": described(integer, "1-6, default 3."),
              "rows": described(integer, "1-6, default 2."),
              "aspect": described({"type": ["string", "number"]},
                                  "Frame shape, e.g. 16:9 (default), 2.39:1."),
              "paper": one_of("a4", "a3", "letter"),
              "orientation": one_of("landscape", "portrait"),
              "fit": described(one_of("contain", "cover"), "How pictures fill frames."),
              "dpi": described(integer, "72-300, default 150."),
              "preview": preview},
             required=["frames"], image=True),
        tool("timeline",
             "Draw a timeline or a Gantt chart as a new document with editable "
             "vector shapes; labels never overlap. Give `events` (all dated, "
             "placed to scale; or all undated, in the order given) or `tasks` "
             "(Gantt: start plus end or duration; duration is end minus start, "
             "and 0 makes a milestone; so end is the day after the last one "
             "worked).",
             {"events": objects(["label"], label=string, date=when, note=string),
              "tasks": objects(["label", "start"], label=string, start=when,
                               end=when,
                               duration=described(number, "Days (or units)."),
                               group=string),
              "name": name, "title": string,
              "orientation": described(
                  one_of("auto", "horizontal", "vertical"),
                  "Events only; auto goes vertical when there are many."),
              "spacing": described(one_of("proportional", "even"),
                                   "Dated horizontal timelines."),
              "width": described(integer, "Canvas width in px, 800-8000."),
              "dpi": described(integer, "72-300, default 150."),
              "preview": preview},
             image=True),
        tool("book_cover",
             "Make a print-ready wrap cover as a new document: back, spine and "
             "front with bleed, spine width from page count and paper "
             "thickness, guides at trim, folds and safe margins, and fitted "
             "editable title, author, blurb and top-to-bottom spine text. Check "
             "`warnings`. A hidden 'Cover guides' layer draws the guide lines.",
             {"title": string, "subtitle": string, "author": string,
              "back_text": string,
              "spine_text": described(string, "Default: title and author."),
              "name": name,
              "trim": one_of("5x8", "5.5x8.5", "6x9", "8.5x11", "a4", "a5", "b5",
                             "b-format"),
              "trim_width_mm": number, "trim_height_mm": number,
              "pages": described(integer, "Page count of the book block."),
              "paper_thickness_mm": described(
                  number, "One sheet (2 pages); default 0.1144, KDP white."),
              "spine_mm": described(number, "Printer's spine width; overrides pages."),
              "bleed_mm": described(number, "Default 3.175."),
              "safe_mm": described(number, "Text inset from trim and folds; default 6.35."),
              "dpi": described(integer, "72-600, default 300."),
              "background": described(string, "Cover colour, #rrggbb."),
              "color": described(string, "Text colour; default contrasts."),
              "front_image": described(string, "Art filling the front and its bleed."),
              "back_image": string,
              "barcode": described(boolean, "Reserve a white ISBN box on the back."),
              "show_guides": boolean,
              "preview": preview},
             required=["title"], image=True),
    ]
