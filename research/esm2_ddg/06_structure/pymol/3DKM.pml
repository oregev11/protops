# 3DKM — ESM-2 vs measured stability, coloured by disagreement.
# Open from THIS folder:   pymol pymol/3DKM.pml
#
# Objects:
#   3DKM_error     : B-factor = (ESM-2 z) - (measured z). Red = ESM-2 too optimistic
#                     (thinks the residue tolerates mutation more than it really does),
#                     blue = too pessimistic, white = agreement.
#   3DKM_measured  : B-factor = mean measured ddG (kcal/mol). Blue = destabilizing.
# Only one structure is loaded per object, so no alignment is needed.

load ../data/3DKM_error_bfactor.pdb, 3DKM_error
load ../data/3DKM_measured_bfactor.pdb, 3DKM_measured

hide everything
show cartoon, 3DKM_error or 3DKM_measured
spectrum b, blue_white_red, 3DKM_error
spectrum b, blue_white_orange, 3DKM_measured

# the residues where ESM-2 disagrees most with the measurement
select worst, 3DKM_error and resi 10+50+40+53+56+23
show sticks, worst and not (name C+N+O)
label worst and name CA, "%s%s" % (resn, resi)
color green, worst and name CA

bg_color white
set cartoon_transparency, 0.1
orient 3DKM_error
group 3DKM, 3DKM_error 3DKM_measured

# What to look at:
#  1. Are the red (over-optimistic) residues buried or on the surface?
#  2. Do 3DKM_error and 3DKM_measured disagree in the same places, or everywhere?
#  3. The labelled green residues are the six worst disagreements: [10, 50, 40, 53, 56, 23]
