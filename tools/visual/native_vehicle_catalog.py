"""Measure native vehicle footprints once, alongside the exported map."""


def blueprints(library):
    return sorted((b for b in library.filter('vehicle.*') if b.has_attribute('number_of_wheels')
        and int(b.get_attribute('number_of_wheels'))==4
        and not any(token in b.id for token in ('carlacola','fusorosa','ambulance','firetruck','bus','sprinter','t2'))),
        key=lambda b:b.id)


def measure(world,carla):
    result=[]
    for blueprint in blueprints(world.get_blueprint_library()):
        actor=world.try_spawn_actor(blueprint,carla.Transform(carla.Location(x=0,y=0,z=1000)))
        if actor is None:raise RuntimeError('Cannot measure native vehicle '+blueprint.id)
        try:
            actor.set_simulate_physics(False)
            box=actor.bounding_box
            result.append({'id':blueprint.id,'dimensions':[round(2*box.extent.y,5),
                round(2*box.extent.x,5),round(2*box.extent.z,5)],
                'footprintOffset':[round(box.location.x,5),round(box.location.y,5)]})
        finally:actor.destroy()
    return result
