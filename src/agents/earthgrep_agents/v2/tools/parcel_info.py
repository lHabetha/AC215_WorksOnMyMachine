"""`parcel_info` (Massachusetts agent, v2/agents.py): the property tax parcel(s) at points or street
addresses and their assessor values.

From earthgrep_tools.massgis.parcel_at (MassGIS's statewide parcel service, phase 0; later the `massgis` database on the
data box). Owner names and owner addresses are never fetched.
"""

import asyncio

from earthgrep.agent_schemas import ToolStatus
from earthgrep.runlog import get_logger
from earthgrep_agents.v2.api import ToolContext, ToolResult
from earthgrep_agents.v2.schemas import MassAddress, MassPoint, ParcelAt, ParcelInfoIn, ParcelInfoOut

log = get_logger("agents")


class ParcelInfoTool:
    name = "parcel_info"
    input_model = ParcelInfoIn
    output_model = ParcelInfoOut

    async def run(self, ctx: ToolContext, inp: ParcelInfoIn) -> ToolResult:
        from earthgrep_tools import ToolError, massgis

        async def one(i: int, p: MassPoint) -> ParcelAt:
            base = ParcelAt(label=p.label or f"point {i + 1}", lon=p.lon, lat=p.lat)
            try:
                found = await massgis.parcel_at(p.lon, p.lat)
            except ToolError as e:
                return base.model_copy(update={"error": str(e)[:200]})
            if not found:
                return base.model_copy(update={"error": "no parcel mapped here (water, a road, or outside MA)"})
            return base.model_copy(update={"parcels": found})

        async def by_address(a: MassAddress) -> ParcelAt:
            addr = massgis.site_addr(a.street)
            base = ParcelAt(label=a.label or f"{addr}, {a.town}", address=f"{addr}, {a.town.upper()}")
            try:
                found = await massgis.parcel_by_address(a.street, a.town)
            except ToolError as e:
                return base.model_copy(update={"error": str(e)[:200]})
            if not found:
                return base.model_copy(
                    update={"error": "no parcel with this address in this town (check the spelling)"}
                )
            first = found[0]
            parcels = [{k: v for k, v in f.items() if k not in ("lon", "lat")} for f in found]
            return base.model_copy(update={"lon": first.get("lon"), "lat": first.get("lat"), "parcels": parcels})

        found = list(
            await asyncio.gather(
                *(one(i, p) for i, p in enumerate(inp.points)), *(by_address(a) for a in inp.addresses)
            )
        )
        n = sum(len(f.parcels) for f in found)
        status = ToolStatus.ok if n else ToolStatus.error
        nxt = (
            "Compare the assessor values with what the photos show (e.g. BLD_AREA against the roof size); give owners "
            "no names. An address's lon/lat is the parcel's centre: use it for massgis_look."
            if n
            else "No parcel came: say so, move the point onto the lot, or check the address."
        )  # fmt: skip
        out = ParcelInfoOut(status=status, next=nxt, budget=await ctx.budget(), found=found)
        log.info("v2 parcel_info", extra={"run_id": ctx.run_id, "job_id": ctx.job_id, "parcels": n})
        return ToolResult(output=out, summary=f"{n} parcels at {len(found)} points or addresses")
