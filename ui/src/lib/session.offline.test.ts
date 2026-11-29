import { beforeEach, describe, expect, it, vi } from "vitest";
import { currentSlideId, visibleSlide } from "./seatState";
import { projectedSlideIds } from "./pending";
import { SeatSession } from "./session.svelte";
const calls = vi.hoisted(() => ({
  acquire: vi.fn(), release: vi.fn(), watch: vi.fn(),
  addSlide: vi.fn(async (version: number) => ({status:"PENDING_SYNC",intention:{
    request_id:"create-" + version,operation:"create_slide",lifecycle:"PENDING_SYNC",
    status:null,reason:null,element_id:null,slide_id:"new-" + version,expected_deck_version:version,
    insert_after_slide_id:version === 1 ? "slide" : "new-1",
    slide:{metadata:{slide_id:"new-" + version,background:"#ffffffff"},elements:[]}
  }})),
  update: vi.fn(async () => ({status:"PENDING_SYNC"})),
  remove: vi.fn(async () => ({status:"PENDING_SYNC"})),
}));
vi.mock("./api", () => ({ api: {watch:calls.watch}, editApi: () => calls, eventsUrl: () => "" }));

function offline() {
  const session = new SeatSession("a");
  session.state.seat = {seat_id:"a",signed_in:true,online:false,user:{user_id:"u",first_name:"user",last_name:"",email:"user@example.test"}};
  session.state.openDeckId = "deck";
  session.state.slide = {deck_id:"deck",slide_id:"slide",deck_version:1,applied_index:1,
    slide:{metadata:{slide_id:"slide",background:"#ffffffff"},elements:[{
      element_id:"element",kind:"text_box",version:1,
      configuration:{content:"original",font_families:[],generic_fallback:"sans-serif",font_size:2400,color:"#000000ff",x:0,y:0}
    }]}};
  return session;
}
describe("offline selection and edits", () => {
  beforeEach(() => vi.clearAllMocks());
  it("selects and switches elements locally without acquiring or releasing locks", async () => {
    const session = offline();
    await session.select("element");
    expect(session.state.selectedElementId).toBe("element");
    await session.deselect();
    expect(calls.acquire).not.toHaveBeenCalled();
    expect(calls.release).not.toHaveBeenCalled();
  });
  it("shows and selects consecutive offline-created slides despite cached fallback events", async () => {
    const session = offline();
    session.state.deck = {deck_id:"deck",name:"deck",width_px:1280,height_px:720,
      owner:{user_id:"u",first_name:"user",last_name:""},slide_ids:["slide"],
      deck_version:1,deck_settings_version:0,effective_access:"OWNER",access_version:1,applied_index:1};
    await session.addSlide();
    expect(currentSlideId(session.state)).toBe("new-1");
    expect(visibleSlide(session.state)?.slide?.metadata.slide_id).toBe("new-1");
    // An offline cache read still describes the original slide.
    session.handle({type:"slide",data:{deck_id:"deck",slide_id:"slide",
      slide:session.state.slide!.slide,deck_version:1,applied_index:1}});
    expect(currentSlideId(session.state)).toBe("new-1");
    await session.addSlide();
    expect(calls.addSlide).toHaveBeenLastCalledWith(2,"new-1");
    expect(projectedSlideIds(session.state.deck!,session.state.journal)).toEqual(["slide","new-1","new-2"]);
    expect(currentSlideId(session.state)).toBe("new-2");
    expect(calls.acquire).not.toHaveBeenCalled();
  });
  it("queues saves and deletes without inventing fencing authority", async () => {
    const session = offline();
    await session.select("element");
    await session.updateSelected({content:"offline edit"});
    expect(calls.update).toHaveBeenCalledWith("element",{content:"offline edit"},null,1);
    await session.deleteSelected();
    expect(calls.remove).toHaveBeenCalledWith("element",null,1);
    expect(calls.acquire).not.toHaveBeenCalled();
  });
});
