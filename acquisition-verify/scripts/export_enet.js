const pageUuid = __CLI__.args.page_uuid;
const page = await eda.dmt_Schematic.getCurrentSchematicPageInfo();
if (!page || page.uuid !== pageUuid) {
  throw new Error('Target schematic page is not the active page of this session');
}
const netlist = await eda.sch_ManufactureData.getNetlistFile('acquisition', 'JLCEDA');
if (!netlist || !netlist.size) throw new Error('Current schematic returned no netlist');
const text = await netlist.text();
const after = await eda.dmt_Schematic.getCurrentSchematicPageInfo();
if (!after || after.uuid !== pageUuid) throw new Error('Schematic selection changed during export');
return {page_uuid: pageUuid, netlist: text};
