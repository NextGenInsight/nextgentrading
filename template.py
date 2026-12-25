import json
import sys

from layout import rows, spec


def decorate(ids, env, init=False):
    data = rows(env)
    out = []
    dark = dict(red=0.09, green=0.21, blue=0.34)
    muted = dict(red=0.31, green=0.43, blue=0.58)
    pale = dict(red=0.88, green=0.93, blue=0.97)
    teal = dict(red=0.86, green=0.96, blue=0.93)
    accent = (
        dict(red=0.03, green=0.39, blue=0.34)
        if env == "LIVE"
        else dict(red=0.09, green=0.34, blue=0.61)
    )
    for k, lines in data.items():
        sid = ids[k]
        n = len(lines[1])

        def area(i, end, j=0, right=n):
            return dict(
                sheetId=sid,
                startRowIndex=i,
                endRowIndex=end,
                startColumnIndex=j,
                endColumnIndex=right,
            )

        def fmt(r, **kw):
            out.append(
                dict(
                    repeatCell=dict(
                        range=r,
                        cell=dict(userEnteredFormat=kw),
                        fields=",".join("userEnteredFormat." + p for p in kw),
                    )
                )
            )

        def size(dim, i, end, px):
            out.append(
                dict(
                    updateDimensionProperties=dict(
                        range=dict(
                            sheetId=sid, dimension=dim, startIndex=i, endIndex=end
                        ),
                        properties=dict(pixelSize=px),
                        fields="pixelSize",
                    )
                )
            )

        out.append(
            dict(
                updateSheetProperties=dict(
                    properties=dict(
                        sheetId=sid,
                        tabColor=accent,
                        gridProperties=dict(frozenRowCount=2, hideGridlines=True),
                    ),
                    fields="tabColor,gridProperties.frozenRowCount,gridProperties.hideGridlines",
                )
            )
        )
        if init:
            out.append(dict(mergeCells=dict(range=area(0, 1), mergeType="MERGE_ALL")))
            widths = {
                "Rules": [285, 130, 570, 125],
                "Rules Guide": [285, 155, 560, 130],
                "Dashboard": [270, 210, 295, 160],
                "Master": [145, 145, 160, 160, 210, 205, 170],
            }.get(k, [270, 750] if n == 2 else [160] * n)
            for i, w in enumerate(widths):
                size("COLUMNS", i, i + 1, w)
            fmt(
                area(0, 1),
                backgroundColor=accent,
                textFormat=dict(
                    bold=True, fontSize=15, foregroundColor=dict(red=1, green=1, blue=1)
                ),
            )
            fmt(
                area(1, 2),
                backgroundColor=pale,
                textFormat=dict(bold=True, foregroundColor=dark),
            )
        size(
            "ROWS",
            0,
            max(2, len(lines)),
            66 if n == 2 or "Guide" in k else 54,
        )
        fmt(area(0, 1000), verticalAlignment="MIDDLE", wrapStrategy="WRAP")
        if k == "Master":
            fmt(area(2, 22), backgroundColor=teal)
            size("ROWS", 2, 22, 36)
        if k == "Rules":
            fmt(area(2, len(lines), 1, 2), backgroundColor=teal)
        if k in ["Master", "Rules"]:
            for r in (
                [area(2, 22, 0, 1)]
                if k == "Master"
                else [
                    area(i, i + 1, 1, 2)
                    for i, s in enumerate(spec, 2)
                    if isinstance(s[1], str)
                ]
            ):
                out.append(
                    dict(
                        setDataValidation=dict(
                            range=r,
                            rule=dict(
                                condition=dict(
                                    type="ONE_OF_LIST",
                                    values=[
                                        dict(userEnteredValue=v) for v in ["Y", "N"]
                                    ],
                                ),
                                strict=True,
                                showCustomUi=True,
                            ),
                        )
                    )
                )
        for i, line in enumerate(lines):
            for j, v in enumerate(line):
                rich = (
                    isinstance(v, str) and " / " in v and any(ord(c) > 44000 for c in v)
                )
                if not init and not rich:
                    continue
                cell = dict(
                    userEnteredValue={
                        (
                            "numberValue"
                            if not isinstance(v, str)
                            else "formulaValue"
                            if v.startswith("=")
                            else "stringValue"
                        ): v
                    }
                )
                if rich:
                    cell["textFormatRuns"] = [
                        dict(
                            startIndex=0,
                            format=dict(foregroundColor=dark, bold=i == 1 or j == 0),
                        ),
                        dict(
                            startIndex=v.index(" / "),
                            format=dict(foregroundColor=muted, bold=False, fontSize=10),
                        ),
                    ]
                out.append(
                    dict(
                        updateCells=dict(
                            start=dict(sheetId=sid, rowIndex=i, columnIndex=j),
                            rows=[dict(values=[cell])],
                            fields="userEnteredValue,textFormatRuns",
                        )
                    )
                )
        if k in ("Daily", "Performance"):
            for col, typ, title in (
                [
                    (5, "COLUMN", "Realized USD by day and symbol"),
                    (10, "LINE", "Account equity • USD"),
                ]
                if k == "Daily"
                else [(1, "COLUMN", "Net realized USD by period")]
            ):

                def source(c):
                    return dict(sourceRange=dict(sources=[area(1, 1000, c, c + 1)]))

                chart = dict(
                    chartType=typ,
                    headerCount=1,
                    legendPosition="NO_LEGEND",
                    domains=[dict(domain=source(0))],
                    series=[dict(series=source(col))],
                )
                out.append(
                    dict(
                        addChart=dict(
                            chart=dict(
                                spec=dict(title=title, basicChart=chart),
                                position=dict(
                                    overlayPosition=dict(
                                        anchorCell=dict(
                                            sheetId=sid,
                                            rowIndex=2 if col != 10 else 16,
                                            columnIndex=n,
                                        ),
                                        widthPixels=540,
                                        heightPixels=300,
                                    )
                                ),
                            )
                        )
                    )
                )
        if k in (
            "Portfolio",
            "Daily",
            "Performance",
            "Orders",
            "Fills",
            "Decision Log",
            "System Log",
            "Change History",
            "Rule Test",
        ):
            size("COLUMNS", 0, n, 195)
            size("ROWS", 2, 1000, 38)
        for col in {
            "Portfolio": [2, 3, 4, 5, 6, 7],
            "Daily": [4, 5, 7, 8, 10],
            "Performance": [1, 2, 5],
            "Fills": [4, 5, 6],
            "Decision Log": [2, 3, 9],
        }.get(k, []):
            fmt(
                area(2, 1000, col, col + 1),
                numberFormat=dict(
                    type="NUMBER", pattern="#,##0.00;[Red](#,##0.00);0.00"
                ),
            )
        if k == "Dashboard":
            for j, title, typ in [
                (1, "Account equity / 계좌 자산", "LINE"),
                (2, "Daily realized / 일별 실현 순익", "COLUMN"),
            ]:

                def series(col):
                    return dict(
                        sourceRange=dict(
                            sources=[
                                dict(
                                    sheetId=ids["Performance"],
                                    startRowIndex=1,
                                    endRowIndex=1000,
                                    startColumnIndex=9 + col,
                                    endColumnIndex=10 + col,
                                )
                            ]
                        )
                    )

                basic = dict(
                    chartType=typ,
                    headerCount=1,
                    legendPosition="NO_LEGEND",
                    domains=[dict(domain=series(0))],
                    series=[dict(series=series(j))],
                )
                out.append(
                    dict(
                        addChart=dict(
                            chart=dict(
                                spec=dict(title=title, basicChart=basic),
                                position=dict(
                                    overlayPosition=dict(
                                        anchorCell=dict(
                                            sheetId=sid,
                                            rowIndex=15,
                                            columnIndex=(j - 1) * 2,
                                        ),
                                        widthPixels=448,
                                        heightPixels=265,
                                    )
                                ),
                            )
                        )
                    )
                )
        if k == "Performance":
            for col, label in enumerate(
                ["Session ET", "Equity USD", "Realized USD"], 9
            ):
                out.append(
                    dict(
                        updateCells=dict(
                            start=dict(sheetId=sid, rowIndex=1, columnIndex=col),
                            rows=[
                                dict(
                                    values=[
                                        dict(userEnteredValue=dict(stringValue=label))
                                    ]
                                )
                            ],
                            fields="userEnteredValue",
                        )
                    )
                )
    return out


if __name__ == "__main__":
    print(json.dumps(decorate(json.loads(sys.argv[1]), sys.argv[2])))
