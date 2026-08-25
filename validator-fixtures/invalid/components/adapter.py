async def locate(item):
    count = await item.count()
    if count != 1:
        raise RuntimeError()
    await item.wait_for(state="visible")
    return await item.get_attribute("data-state")


def target(page):
    return page.get_by_role("button", name="Create")
