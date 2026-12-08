# 2MCH — ESM-2 vs measured stability, coloured by disagreement.
# Open from THIS folder:   pymol pymol/2MCH.pml
#
# Objects:
#   2MCH_error     : B-factor = (ESM-2 z) - (measured z). Red = ESM-2 too optimistic
#                     (thinks the residue tolerates mutation more than it really does),
#                     blue = too pessimistic, white = agreement.
#   2MCH_measured  : B-factor = mean measured ddG (kcal/mol). Blue = destabilizing.
# Only one structure is loaded per object, so no alignment is needed.

load ../data/2MCH_error_bfactor.pdb, 2MCH_error
load ../data/2MCH_measured_bfactor.pdb, 2MCH_measured

hide everything
show cartoon, 2MCH_error or 2MCH_measured
spectrum b, blue_white_red, 2MCH_error
spectrum b, blue_white_orange, 2MCH_measured

# the residues where ESM-2 disagrees most with the measurement
select worst, 2MCH_error and resi 4+3+2+5+1+29
show sticks, worst and not (name C+N+O)
label worst and name CA, "%s%s" % (resn, resi)
color green, worst and name CA

bg_color white
set cartoon_transparency, 0.1
orient 2MCH_error
group 2MCH, 2MCH_error 2MCH_measured

# What to look at:
#  1. Are the red (over-optimistic) residues buried or on the surface?
#  2. Do 2MCH_error and 2MCH_measured disagree in the same places, or everywhere?
#  3. The labelled green residues are the six worst disagreements: [4, 3, 2, 5, 1, 29]
