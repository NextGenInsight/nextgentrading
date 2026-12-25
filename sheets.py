import re
from decimal import Decimal

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

from engine import check, validate
from layout import headers
from template import decorate


class Sheets:
    def __init__(self, env, key, sid):
        check(
            env in ("LIVE", "PAPER") and re.fullmatch(r"[A-Za-z0-9_-]+", sid),
            "CONFIG env",
        )
        self.env = env
        self.http = AuthorizedSession(
            Credentials.from_service_account_file(
                key, scopes=["https://www.googleapis.com/auth/spreadsheets"]
            )
        )
        self.url = "https://sheets.googleapis.com/v4/spreadsheets/" + sid

    def api(self, path="", data=None, params=None):
        r = self.http.request(
            "POST" if data else "GET",
            self.url + path,
            json=data,
            params=params,
            timeout=10,
        )
        check(r.ok, "SYNC " + str(r.status_code))
        return r.json()

    def init(self):
        meta = self.api(
            params={
                "includeGridData": "true",
                "fields": "sheets(properties(sheetId,title),data(rowData(values(userEnteredValue))))",
            }
        )["sheets"]
        check(
            len(meta) == 1
            and not any(g.get("rowData") for g in meta[0].get("data", [])),
            "Require new blank workbook",
        )
        ids = {k: i + 100 for i, k in enumerate(headers)}
        req = [
            dict(addSheet=dict(properties=dict(title=k, sheetId=i)))
            for k, i in ids.items()
        ]
        self.api(
            ":batchUpdate",
            dict(
                requests=req
                + [dict(deleteSheet=dict(sheetId=meta[0]["properties"]["sheetId"]))]
                + decorate(ids, self.env, True)
            ),
        )

    def read(self):
        data = self.api(
            "/values:batchGet",
            params={
                "ranges": ["Master!A1:G23", "Rules!A1:D19"],
                "valueRenderOption": "FORMULA",
            },
        )
        return validate(self.env, *[a.get("values", []) for a in data["valueRanges"]])

    def write(self, data):
        def value(x):
            return float(x) if isinstance(x, Decimal) else "" if x is None else x

        body = [
            {"range": k, "values": [[value(x) for x in line] for line in lines]}
            for k, lines in data.items()
            if lines
        ]
        self.api("/values:batchUpdate", dict(valueInputOption="RAW", data=body))
